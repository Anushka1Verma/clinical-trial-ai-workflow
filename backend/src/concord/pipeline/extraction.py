"""Pull each field's rules out of the protocol with the LLM, and check the LLM's work.

For every field in the confirmed spec:
    1. search.py picks the top-k protocol passages for the field;
    2. the LLM fills in Rule objects from those passages only, each with the passage
       id and an exact quote;
    3. code verifies every rule: the cited passage was one it was shown, the quote
       really is in that passage, and the threshold number appears in the quote.
Rules that fail verification are kept (so a reviewer can see them) but marked
unverified and never used for matching.
"""

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from concord.contracts import FieldSpec, Rule
from concord.llm import LLM
from concord.pipeline.normalize import (
    criterion_from_section,
    field_mismatch,
    normalize_rule,
    rule_identity,
)
from concord.pipeline.protocol import Passage
from concord.pipeline.search import PassageIndex

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You extract laboratory safety rules from a clinical trial protocol.

You are given ONE field to fill and a few numbered protocol passages. Using ONLY those
passages, return every rule that answers THIS field (not other lab rules that happen to
be nearby). A rule is: a lab parameter, a comparison (>, >=, <, <=, =, between), a
threshold, what the threshold is relative to (absolute amount, xULN, xLLN, xBaseline),
the unit of an absolute threshold, when it applies (timepoint), the action taken
(exclude, interrupt_dosing, reduce_dose, discontinue, repeat_test, monitor) with any
detail (e.g. "for > 2 weeks", "re-initiate only when ALC > 500 cells/uL").

Rules:
- COPY, do not convert: give the comparator exactly as the protocol writes it
  ("platelet count >= 100" -> comparator ">=", even in an inclusion criterion).
- criterion: "inclusion" if the sentence is an inclusion criterion, "exclusion" if it is
  an exclusion criterion, otherwise "other". (Code turns inclusion criteria into the
  condition that excludes.)
- A field can have several rules (e.g. one action at 3 x ULN and another at 5 x ULN).
  Return each as its own item.
- For every rule give passage_id and quote: a short EXACT copy of the sentence or list
  item that states it, character for character from the passage.
- Write numbers as numbers: "3 x ULN" -> threshold 3, threshold_basis "xULN".
  "100 x 10^9/L" -> threshold 100, threshold_basis "absolute", unit "10^9/L".
  PDF text often loses superscripts: "x 109/L" or "x 10 9 /L" means x 10^9/L.
- Conditions that change the rule (a duration, a second test, a restart condition) go
  in action_detail.
- timepoint: the visit named, otherwise "any".
- Ignore text that describes earlier protocol versions or a summary of changes.
- If the passages do not state a rule for this field, return {"rules": []}.
  Never guess or use outside knowledge.
"""


class RuleDraft(Rule):
    """A rule as the LLM returns it: a Rule plus where it says it found it.

    `criterion` says whether the quote is an inclusion or exclusion criterion; code
    (normalize.py) uses it to put eligibility rules in their excluding form.
    """

    passage_id: int
    quote: str = Field(min_length=1)
    criterion: Literal["inclusion", "exclusion", "other"] = "other"


class ExtractionAnswer(BaseModel):
    """The LLM's answer for one field."""

    rules: list[RuleDraft]


@dataclass
class FoundRule:
    """A protocol rule after verification, ready to be stored.

    Attributes:
        field_key: The field it belongs to.
        rule: The rule itself (no passage/quote).
        evidence: {"passage_id", "page", "pages", "section", "quote"}.
        verified: True when the quote and threshold check out.
        note: Why it is unverified ("" when verified).
    """

    field_key: str
    rule: Rule
    evidence: dict[str, Any] = field(default_factory=dict)
    verified: bool = True
    note: str = ""


_REPLACEMENTS = {"×": "x", "≤": "<=", "≥": ">=", "–": "-", "—": "-", "µ": "u", "μ": "u"}


def normalize_text(text: str) -> str:
    """Normalize text for comparison: unicode forms, symbols, case and whitespace.

    Args:
        text: Any text.

    Returns:
        Lowercase text with "×"->"x", "≤"->"<=", dashes unified and runs of whitespace
        collapsed, so a PDF's "≤ 3 × ULN" equals a typed "<= 3 x ULN".
    """
    text = unicodedata.normalize("NFKC", text)
    for a, b in _REPLACEMENTS.items():
        text = text.replace(a, b)
    return " ".join(text.lower().split())


def quote_in_passage(quote: str, passage_text: str, min_score: float = 92.0) -> bool:
    """Is the quote really in the passage?

    Exact (normalized) substring first; otherwise a fuzzy partial match tolerates
    small PDF artefacts (hyphenation, ligatures, a dropped space).

    Args:
        quote: The quote the LLM returned.
        passage_text: The passage it claims to quote.
        min_score: RapidFuzz partial_ratio needed for a fuzzy match (0-100).

    Returns:
        True when the quote is found.
    """
    q, p = normalize_text(quote), normalize_text(passage_text)
    if not q:
        return False
    if q in p:
        return True
    # Fuzzy matching forgives a changed digit ("< 40" vs "< 30" is one character), so
    # every number in the quote must also be written in the passage.
    if not numbers_in(q) <= numbers_in(p):
        return False
    # Short quotes must match exactly; fuzzy matching them is too forgiving.
    return len(q) >= 20 and fuzz.partial_ratio(q, p) >= min_score


_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def numbers_in(text: str) -> set[float]:
    """All numbers written in a text ("1,500 or 2.5 x ULN" -> {1500.0, 2.5})."""
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # thousands separators
    return {float(n) for n in _NUMBER.findall(text)}


def threshold_in_quote(rule: Rule, quote: str) -> bool:
    """Does the quote actually contain the rule's threshold number(s)?

    Catches the LLM quoting the right sentence but writing a different number.

    Args:
        rule: The extracted rule.
        quote: Its quote.

    Returns:
        True when threshold (and threshold_high, if any) appear in the quote.
    """
    found = numbers_in(quote)
    wanted = [rule.threshold] + ([rule.threshold_high] if rule.threshold_high is not None else [])
    return all(any(abs(w - f) < 1e-9 for f in found) for w in wanted)


def build_query(spec: FieldSpec) -> str:
    """The search query for a field: label, parameter, description and search terms."""
    return " ".join([spec.label, spec.parameter, spec.description, *spec.search_terms])


def verify(draft: RuleDraft, field_key: str, shown: dict[int, Passage]) -> list[FoundRule]:
    """Check one LLM draft (passage, quote, threshold), then normalize it.

    Args:
        draft: The rule the LLM returned.
        field_key: The field being extracted.
        shown: The passages the LLM was shown, by id.

    Returns:
        Usually one FoundRule; two when the quote covers a pair of parameters
        ("ALT or AST > 8 x ULN"). When a check fails, one FoundRule with
        `verified` False, a `note` saying why, and the rule exactly as the LLM gave it.
    """
    rule = Rule.model_validate(draft.model_dump(exclude={"passage_id", "quote", "criterion"}))
    evidence: dict[str, Any] = {"passage_id": draft.passage_id, "quote": draft.quote}
    passage = shown.get(draft.passage_id)
    if passage is None:
        return [FoundRule(field_key, rule, evidence, False, "Cites a passage it was not shown.")]
    if not quote_in_passage(draft.quote, passage.text):
        # A section split across two passages: the model may cite the neighbour.
        # Accept the quote only if it is in another passage it was shown.
        other = next(
            (
                p
                for p in shown.values()
                if p.id != passage.id and quote_in_passage(draft.quote, p.text)
            ),
            None,
        )
        if other is None:
            evidence |= {
                "section": passage.section,
                "pages": passage.pages,
                "page": passage.pages[0] if passage.pages else None,
            }
            return [
                FoundRule(field_key, rule, evidence, False, "Quote not found in the protocol text.")
            ]
        evidence |= {"passage_id": other.id, "cited_passage_id": draft.passage_id}
        passage = other
    criterion = criterion_from_section(passage.section, draft.criterion)
    evidence |= {
        "section": passage.section,
        "pages": passage.pages,
        "page": passage.pages[0] if passage.pages else None,
        "criterion": criterion,
    }
    if not threshold_in_quote(rule, draft.quote):
        return [
            FoundRule(field_key, rule, evidence, False, "Threshold number is not in the quote.")
        ]

    # The AI copied; code converts (inclusion -> excluding form, unit, ALT/AST pairs).
    rules, changes = normalize_rule(rule, draft.quote, criterion)
    if changes:
        evidence["normalized"] = changes
    return [FoundRule(field_key, r, dict(evidence)) for r in rules]


def dedupe(found: list[FoundRule]) -> list[FoundRule]:
    """Keep each distinct rule once (a synopsis repeats the eligibility criteria).

    A verified rule wins over an unverified copy of the same rule. The pages of the
    copies are kept in the evidence as "also_on_pages".

    Args:
        found: One field's rules, in the order found.

    Returns:
        The rules without duplicates, in first-seen order.
    """
    kept: dict[str, FoundRule] = {}
    for f in sorted(found, key=lambda f: not f.verified):  # verified first, stable order
        key = rule_identity(f.rule)
        if key not in kept:
            kept[key] = f
            continue
        page = f.evidence.get("page")
        also = kept[key].evidence.setdefault("also_on_pages", [])
        if page is not None and page != kept[key].evidence.get("page") and page not in also:
            also.append(page)
    order = {id(f): i for i, f in enumerate(found)}
    return sorted(kept.values(), key=lambda f: order[id(f)])


def extract_field(
    spec: FieldSpec, index: PassageIndex, llm: LLM, top_k: int = 5
) -> list[FoundRule]:
    """Extract and verify the rules for one field.

    Args:
        spec: The field to fill.
        index: Search index over the protocol passages.
        llm: The language model client.
        top_k: How many passages to show the LLM.

    Returns:
        Verified and unverified rules for this field (empty when none were found).
    """
    passages = sorted(index.search(build_query(spec), top_k), key=lambda p: p.id)
    if not passages:
        return []
    user = (
        f"Field: {spec.key}\nLabel: {spec.label}\nLab parameter: {spec.parameter or '-'}\n"
        f"What is needed: {spec.description or spec.label}\n\nProtocol passages:\n\n"
        + "\n\n".join(p.render() for p in passages)
    )
    answer = llm.chat_json(SYSTEM_PROMPT, user, ExtractionAnswer)
    shown = {p.id: p for p in passages}
    found = dedupe([f for d in answer.rules for f in verify(d, spec.key, shown)])
    for f in found:
        # A rule for another test or timepoint was picked up from a nearby sentence:
        # keep it for the reviewer, but never match on it.
        if f.verified and (why := field_mismatch(f.rule, spec)):
            f.verified, f.note = False, why
        # The spec may know the LOINC code even when the protocol does not say it
        # (only for the field's own test, not e.g. AST in an ALT field).
        if (
            f.rule.loinc_code is None
            and spec.loinc_code
            and normalize_text(f.rule.parameter) == normalize_text(spec.parameter)
        ):
            f.rule = f.rule.model_copy(update={"loinc_code": spec.loinc_code})
    return found


def extract_protocol_rules(
    specs: list[FieldSpec], index: PassageIndex, llm: LLM, top_k: int = 5
) -> list[FoundRule]:
    """Extract rules for every field of the spec (one LLM call per field).

    Args:
        specs: The confirmed field spec.
        index: Search index over the protocol passages.
        llm: The language model client.
        top_k: Passages per field.

    Returns:
        All found rules, in spec order.
    """
    found: list[FoundRule] = []
    for spec in specs:
        rules = extract_field(spec, index, llm, top_k)
        log.info(
            "%s: %d rule(s), %d unverified",
            spec.key,
            len(rules),
            sum(not r.verified for r in rules),
        )
        found += rules
    return found
