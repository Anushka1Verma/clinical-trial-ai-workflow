"""Find the fields in the protocol: every lab rule the protocol states becomes a field.

The protocol defines what the CRF and SAP must carry. This module reads it and drafts
the field list (the CRF/SAP templates, when given, only check and extend that list;
see field_spec.py).

    1. code picks the candidate passages: a comparison, a number and a lab term
       ("platelet count >= 100 x 10 9 /L", "ALT or AST > 8 x ULN");
    2. the LLM names the fields those passages state, citing the passage ids;
    3. code drops fields that cite passages the LLM was not shown or name a test that
       is not a laboratory test (heart rate, FEV1, hepatitis B), decides the
       timepoint from the protocol's own heading (inclusion/exclusion -> screening),
       merges the same field found twice (synopsis + body), and records where in the
       protocol each field is stated.
"""

import logging
import re

from pydantic import BaseModel, Field

from concord.contracts import FieldOrigin, FieldSpec
from concord.llm import LLM
from concord.pipeline.field_spec import slugify
from concord.pipeline.normalize import criterion_from_section, lab_test_words
from concord.pipeline.protocol import Passage

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You read a clinical trial protocol to list the LABORATORY SAFETY RULES it states.

You are given numbered protocol passages. Every lab parameter with a limit and what
happens when the limit is crossed (not eligible, dose interrupted, dose reduced,
treatment discontinued, test repeated, closer monitoring) is one field. Examples:
"platelet count >= 100 x 10^9/L" in the inclusion criteria, "ALT or AST > 8 x ULN"
as a reason to discontinue, "ALC < 200 cells/uL: interrupt treatment".

For each field return:
- key: a stable lowercase snake_case id, e.g. platelet_eligibility, liver_injury_stopping
- label: a short human label, e.g. "Platelet count eligibility limit"
- description: one sentence on what the rule is about and WHEN it applies
  (screening eligibility, or during treatment)
- parameter: the lab test, e.g. "Platelet count" (for "ALT or AST" use "ALT/AST")
- loinc_code: the LOINC code if you are sure of it, else null
- timepoint: "screening" for eligibility (inclusion/exclusion) limits, "any" for rules
  applied during treatment
- search_terms: 3-8 words or phrases that appear near this rule in the protocol
- passage_ids: the [passage N] numbers that state it (at least one)

Rules:
- One field per lab test and timepoint: the screening limit for ANC and the ANC rule
  during treatment are two fields. Several thresholds for the same test at the same
  timepoint (e.g. ALT > 3, > 5, > 8 x ULN) are ONE field.
- Only laboratory tests (blood, urine, chemistry, hematology). Ignore vital signs, ECG,
  lung function, imaging, questionnaires and non-numeric criteria.
- Ignore descriptions of earlier protocol versions or a summary of changes.
- Never invent a field the passages do not state. If there is none, return {"fields": []}.
"""


class DiscoveredField(BaseModel):
    """One field as the LLM proposes it from protocol passages."""

    key: str
    label: str
    description: str = ""
    parameter: str = ""
    loinc_code: str | None = None
    timepoint: str = ""
    search_terms: list[str] = Field(default_factory=list)
    passage_ids: list[int] = Field(default_factory=list)


class DiscoveryAnswer(BaseModel):
    """The LLM's answer for one batch of passages."""

    fields: list[DiscoveredField]


# A passage is a candidate when it has a comparison, a number and a lab term.
_COMPARISON = re.compile(
    r"[<>≤≥]|\b(?:below|above|greater than|less than|exceed\w*|at least|at most|"
    r"no more than|no less than|within normal limits)\b",
    re.I,
)
_NUMBER = re.compile(r"\d")
_LAB_TERM = re.compile(
    r"\bULN\b|\bLLN\b|upper limit of normal|lower limit of normal|/\s*[µμu]?L\b|/\s*dL\b|"
    r"\bmmol|[µμ]mol|\bcells?\b|\bcount\b|\bALT\b|\bAST\b|bilirubin|creatinine|"
    r"h(?:a)?emoglobin|platelet|neutrophil|lymphocyte|leukocyte|white blood cell|HbA1c|"
    r"eGFR|glomerular|\bINR\b|albumin|potassium|sodium|glucose|lipase|amylase|"
    r"alkaline phosphatase|\bALP\b|\bGGT\b|troponin|\bTSH\b",
    re.I,
)


def is_candidate(passage: Passage) -> bool:
    """Could this passage state a lab rule? (comparison + number + lab term)"""
    t = passage.text
    return bool(_COMPARISON.search(t) and _NUMBER.search(t) and _LAB_TERM.search(t))


def batches(passages: list[Passage], max_chars: int) -> list[list[Passage]]:
    """Group passages into LLM calls of at most `max_chars` characters each (in order)."""
    groups: list[list[Passage]] = []
    size = 0
    for p in passages:
        length = len(p.render())
        if groups and size + length <= max_chars:
            groups[-1].append(p)
            size += length
        else:
            groups.append([p])
            size = length
    return groups


# Not laboratory tests: vital signs, ECG, lung function, infections screened by history,
# medications. The prompt says to skip them; a small model sometimes lists them anyway.
_NOT_LAB = re.compile(
    r"heart rate|pulse|blood pressure|\bbp\b|systolic|diastolic|\bqt|\becg\b|"
    r"electrocardio|\bfev|\bfvc\b|\bdlco\b|spirometr|pulmonary function|lung function|"
    r"weight|\bbmi\b|temperature|tubercul|\btb\b|hepatitis|\bhiv\b|drug|medication|"
    r"vaccin|pregnan|questionnaire|score\b",
    re.I,
)


def is_lab_test(name: str) -> bool:
    """False for tests that are not laboratory tests (heart rate, FEV1, QTcF, hepatitis B)."""
    return bool(name.strip()) and not _NOT_LAB.search(name)


def same_identity(a: tuple[frozenset[str], str], b: tuple[frozenset[str], str]) -> bool:
    """Two identities name the same field: same timepoint, and one test's words contain
    the other's ("estimated glomerular filtration rate" and "... rate (eGFR)")."""
    return a[1] == b[1] and bool(a[0]) and bool(b[0]) and (a[0] <= b[0] or b[0] <= a[0])


def field_identity(parameter: str, timepoint: str) -> tuple[frozenset[str], str]:
    """What makes two fields the same field: the lab test's words and the timepoint.

    "Platelet count" at screening found in the synopsis and "Platelets" at screening in
    section 4.1 are one field, whatever key the LLM gave each time.
    """
    tp = timepoint.strip().lower().replace(" ", "_") or "any"
    return frozenset(lab_test_words(parameter)), tp


def describe_location(passages: list[Passage]) -> str:
    """Where in the protocol a field is stated, e.g. "p. 5 (Synopsis); p. 31 (4.1 ...)"."""
    parts: list[str] = []
    for p in passages:
        page = f"p. {p.pages[0]}" if p.pages else "p. ?"
        part = f"{page} ({p.section})" if p.section else page
        if part not in parts:
            parts.append(part)
    return "; ".join(parts)


def discover_fields(
    passages: list[Passage], llm: LLM, *, batch_chars: int = 9000
) -> list[FieldSpec]:
    """Draft the field spec from the protocol.

    Args:
        passages: The searchable protocol passages (summary of changes already removed).
        llm: The language model client.
        batch_chars: Passage text per LLM call.

    Returns:
        One FieldSpec per lab rule field the protocol states (found_in "protocol"),
        in the order first found.
    """
    candidates = [p for p in passages if is_candidate(p)]
    by_id = {p.id: p for p in candidates}
    log.info("Field discovery: %d of %d passages are candidates", len(candidates), len(passages))

    merged: dict[tuple[frozenset[str], str], dict] = {}
    for group in batches(candidates, batch_chars):
        shown = {p.id for p in group}
        user = "Protocol passages:\n\n" + "\n\n".join(p.render() for p in group)
        for f in llm.chat_json(SYSTEM_PROMPT, user, DiscoveryAnswer).fields:
            cited = [by_id[i] for i in f.passage_ids if i in shown]
            if not cited:
                log.warning("Dropping field %r: it cites no passage it was shown", f.key)
                continue
            # The protocol's heading decides screening vs during treatment when it can.
            criteria = {criterion_from_section(p.section, "other") for p in cited}
            timepoint = (
                "screening"
                if criteria & {"inclusion", "exclusion"}
                else (f.timepoint.strip() or "any")
            )
            test = f.parameter or f.label
            if not is_lab_test(test):
                log.info("Dropping field %r: %r is not a laboratory test", f.key, test)
                continue
            ident = field_identity(test, timepoint)
            same = next((k for k in merged if same_identity(k, ident)), None)
            if same is not None:
                m = merged[same]
                m["passages"] += [p for p in cited if p not in m["passages"]]
                m["search_terms"] = list(dict.fromkeys(m["search_terms"] + f.search_terms))
                m["loinc_code"] = m["loinc_code"] or f.loinc_code
                continue
            merged[ident] = {
                "key": slugify(f.key or f.label),
                "label": (f.label.strip() or f.key)[:255],
                "description": f.description.strip(),
                "parameter": f.parameter.strip(),
                "loinc_code": (f.loinc_code or "").strip() or None,
                "timepoint": timepoint,
                "search_terms": [t.strip() for t in f.search_terms if t.strip()],
                "passages": cited,
            }

    specs: list[FieldSpec] = []
    used: set[str] = set()
    for m in merged.values():
        key = m["key"]
        n = 2
        while key in used:  # two different fields given the same key
            key = f"{m['key']}_{n}"
            n += 1
        used.add(key)
        specs.append(
            FieldSpec(
                key=key,
                label=m["label"],
                description=m["description"],
                found_in=FieldOrigin.PROTOCOL,
                protocol_location=describe_location(m["passages"]),
                parameter=m["parameter"],
                loinc_code=m["loinc_code"],
                search_terms=m["search_terms"],
                timepoint=m["timepoint"],
            )
        )
    return specs
