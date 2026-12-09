"""Build the field spec: the lab-rule fields the CRF and SAP will carry.

The PROTOCOL defines the fields. The CRF and SAP templates are optional; when given,
they are an add-on and a guard:

    protocol passages  --discovery.py (LLM + checks)-->  protocol fields   (always)
    template items     --LLM + checks-->                 template fields   (optional)
    combine():
      - a protocol field a template also asks for  -> found_in "both" (template key kept,
        so the form's own field name is used)
      - a protocol field no template asks for      -> found_in "protocol" (added to the
        CRF/SAP: the protocol requires it)
      - a template field the protocol does not state -> found_in "template" (kept, so the
        CRF/SAP still carry it; extraction then finds no protocol rule and opens a
        "missing in protocol" ticket, which a person must decide)
      - on a re-run with a changed protocol, the previously confirmed fields are carried
        over (their keys, labels and descriptions win) so the reviewer only checks
        what is new; a confirmed field the new protocol no longer states is kept too.

A person then reviews and confirms the list (API: /field-spec). A confirmed spec is
reused for every later run and for other workflows with the identical protocol and
templates, identified by `spec_fingerprint`.
"""

import hashlib
import logging
import re

from pydantic import BaseModel, Field

from concord.contracts import FieldOrigin, FieldSpec, TemplateSource
from concord.llm import LLM
from concord.pipeline.normalize import lab_test_words
from concord.pipeline.templates import TemplateItem

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You help set up a clinical trial data pipeline. You are given numbered items from a
trial's CRF template and/or SAP template (paragraphs and table rows).

Find every place where the templates ask for a LABORATORY SAFETY RULE:
a lab parameter with a limit or threshold and what happens when it is
crossed (exclusion, dose interruption, dose reduction, discontinuation, repeat test,
monitoring). Examples: "ALT > 3 x ULN -> interrupt dosing", "Platelets < 100 x10^9/L
at screening -> exclude", "Creatinine clearance < 30 mL/min -> discontinue".

For each such field return:
- key: a stable lowercase snake_case id, e.g. alt_hepatotoxicity_stop
- label: a short human label, e.g. "ALT hepatotoxicity stopping rule"
- description: one sentence on what must be filled in
- source_template: "crf", "sap" or "both"
- item_ids: the [numbers] of the items that ask for it (at least one)
- parameter: the lab test, e.g. ALT
- loinc_code: the LOINC code if you are sure of it, else null
- timepoint: "screening" for an eligibility (inclusion/exclusion) limit, "any" for a
  rule applied during treatment
- search_terms: 3-8 words or phrases likely to appear near this rule in a protocol
  (synonyms, abbreviations, section names such as "hepatic toxicity", "dose modification")

Rules:
- One field per distinct rule. Each table row with a blank to fill is usually its own
  field (one per lab test). Eligibility limits at screening and rules applied during
  treatment are different fields, even for the same test. The same rule mentioned in
  both templates is ONE field with source_template "both".
- Ignore everything that is not a lab rule (demographics, visit schedules, signatures,
  general text).
- Never invent fields that no item asks for.
- If no item asks for a lab rule, return {"fields": []}.
"""


class DraftField(BaseModel):
    """One field as the LLM proposes it (before merging and checking)."""

    key: str
    label: str
    description: str = ""
    source_template: TemplateSource = TemplateSource.CRF
    item_ids: list[int] = Field(default_factory=list)
    parameter: str = ""
    loinc_code: str | None = None
    search_terms: list[str] = Field(default_factory=list)
    timepoint: str = ""


class DraftSpec(BaseModel):
    """The LLM's whole answer for one batch of template items."""

    fields: list[DraftField]


def spec_fingerprint(protocol_sha256: str, crf_sha256: str = "", sap_sha256: str = "") -> str:
    """Identify the inputs a field spec was built from: the protocol and any templates.

    Two workflows with the same fingerprint used byte-identical files, so a field spec
    confirmed for one can be reused by the other. A missing template counts as "".

    Args:
        protocol_sha256: SHA-256 of the protocol PDF.
        crf_sha256: SHA-256 of the CRF template, or "" when none was uploaded.
        sap_sha256: SHA-256 of the SAP template, or "" when none was uploaded.

    Returns:
        A 64-character hex digest.
    """
    return hashlib.sha256(
        f"protocol:{protocol_sha256}|crf:{crf_sha256}|sap:{sap_sha256}".encode()
    ).hexdigest()


def slugify(text: str) -> str:
    """Make a valid field key out of any text ("ALT > 3x ULN" -> "alt_3x_uln").

    Args:
        text: Any label or key-like string.

    Returns:
        Lowercase letters, digits and underscores, starting with a letter, max 128 chars.
    """
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    if not slug or not slug[0].isalpha():
        slug = f"field_{slug}".rstrip("_")
    return slug[:128] if len(slug) > 1 else f"{slug}_field"


def _batches(items: list[TemplateItem], size: int) -> list[list[TemplateItem]]:
    """Split items into consecutive groups of at most `size`."""
    return [items[i : i + size] for i in range(0, len(items), size)]


def _merge(drafts: list[DraftField], items_by_id: dict[int, TemplateItem]) -> list[FieldSpec]:
    """Combine drafts from all batches into a clean, de-duplicated field spec.

    - Drafts whose item_ids point at no real item are dropped (the LLM made them up).
    - Drafts with the same key are merged: item ids and search terms are combined,
      and a field seen in both templates becomes source "both".
    - The template location is built from the real items, not from the LLM's words.

    Args:
        drafts: Every DraftField from every batch, in order.
        items_by_id: Template items by id, to check and describe item_ids.

    Returns:
        FieldSpec objects in the order their keys first appeared.
    """
    merged: dict[str, DraftField] = {}
    for d in drafts:
        real_ids = [i for i in d.item_ids if i in items_by_id]
        if not real_ids:
            log.warning("Dropping field %r: it points at no template item", d.key)
            continue
        key = slugify(d.key)
        if key in merged:
            m = merged[key]
            m.item_ids = sorted(set(m.item_ids) | set(real_ids))
            m.search_terms = list(dict.fromkeys(m.search_terms + d.search_terms))
            m.loinc_code = m.loinc_code or d.loinc_code
            m.parameter = m.parameter or d.parameter
            m.timepoint = m.timepoint or d.timepoint
        else:
            merged[key] = d.model_copy(update={"key": key, "item_ids": real_ids})

    specs: list[FieldSpec] = []
    for d in merged.values():
        items = [items_by_id[i] for i in d.item_ids]
        sources = {it.source for it in items}
        source = sources.pop() if len(sources) == 1 else TemplateSource.BOTH
        location = "; ".join(
            " > ".join(p for p in (it.source.value.upper(), it.heading, it.location) if p)
            for it in items
        )
        specs.append(
            FieldSpec(
                key=d.key,
                label=d.label.strip()[:255] or d.key,
                description=d.description.strip(),
                found_in=FieldOrigin.TEMPLATE,
                source_template=source,
                template_location=location,
                parameter=d.parameter.strip(),
                loinc_code=(d.loinc_code or "").strip() or None,
                search_terms=[t.strip() for t in d.search_terms if t.strip()],
                timepoint=d.timepoint.strip(),
            )
        )
    return specs


def template_fields(items: list[TemplateItem], llm: LLM, batch_size: int = 60) -> list[FieldSpec]:
    """Ask the LLM which template items ask for a lab rule (the optional add-on).

    Args:
        items: All items from both templates (templates.read_templates).
        llm: The language model client.
        batch_size: Items per LLM call; long templates take several calls.

    Returns:
        The fields the templates ask for (found_in "template"; combine() decides which
        of them the protocol also states).

    Raises:
        LLMError: The LLM could not be reached or kept returning invalid JSON.
    """
    items_by_id = {it.id: it for it in items}
    drafts: list[DraftField] = []
    for batch in _batches(items, batch_size):
        # Each batch is sent as plain numbered lines; the LLM answers with item ids.
        user = "Template items:\n" + "\n".join(it.render() for it in batch)
        drafts += llm.chat_json(SYSTEM_PROMPT, user, DraftSpec).fields
    return _merge(drafts, items_by_id)


# ------------------------------------------------------------- combining the sources


def _test_words(f: FieldSpec) -> set[str]:
    """The words naming the field's lab test (its parameter, else its label)."""
    return lab_test_words(f.parameter or f.label)


def _all_words(f: FieldSpec) -> set[str]:
    """Every word that describes the field."""
    return lab_test_words(
        " ".join([f.key.replace("_", " "), f.label, f.parameter, *f.search_terms])
    )


def _timepoint(f: FieldSpec) -> str:
    return f.timepoint.strip().lower().replace(" ", "_")


def same_field(a: FieldSpec, b: FieldSpec) -> int:
    """How strongly two fields from different sources are the same field (0 = not).

    Same field when one's lab test words all appear among the other's words
    ("Platelet count" and a template row "Platelets (x10^9/L)") and the timepoints
    agree (an empty timepoint agrees with any; "screening" and "any" do not, since an
    eligibility limit and an on-treatment rule are different fields).

    Returns:
        The number of shared test words (higher = better match), or 0.
    """
    ta, tb = _timepoint(a), _timepoint(b)
    if ta and tb and ta != tb:
        return 0
    wa, wb = _test_words(a), _test_words(b)
    if not wa or not wb:
        return 0
    if wa <= _all_words(b) or wb <= _all_words(a):
        return len(wa & _all_words(b)) + len(wb & _all_words(a))
    return 0


def _pair(left: list[FieldSpec], right: list[FieldSpec]) -> dict[int, int]:
    """Pair each right field with at most one left field, best matches first.

    Returns:
        {index in right: index in left}.
    """
    scored = sorted(
        (
            (-same_field(lf, rf), li, ri)
            for li, lf in enumerate(left)
            for ri, rf in enumerate(right)
            if same_field(lf, rf)
        )
    )
    pairs: dict[int, int] = {}
    used_left: set[int] = set()
    for _, li, ri in scored:
        if ri in pairs or li in used_left:
            continue
        pairs[ri] = li
        used_left.add(li)
    return pairs


def _unique_keys(specs: list[FieldSpec]) -> list[FieldSpec]:
    """Give every field a different key (adds _2, _3 when two fields share one)."""
    seen: set[str] = set()
    out: list[FieldSpec] = []
    for f in specs:
        key, n = f.key, 2
        while key in seen:
            key = f"{f.key}_{n}"[:128]
            n += 1
        seen.add(key)
        out.append(f if key == f.key else f.model_copy(update={"key": key}))
    return out


def combine(
    protocol: list[FieldSpec],
    templates: list[FieldSpec] | None = None,
    previous: list[FieldSpec] | None = None,
) -> tuple[list[FieldSpec], int]:
    """Make the field spec: the protocol's fields, checked and extended by the templates.

    Args:
        protocol: Fields found in the protocol (discovery.discover_fields).
        templates: Fields the CRF/SAP templates ask for, or None when no template was
            uploaded (then the spec is exactly the protocol's fields).
        previous: The last confirmed spec of this workflow (a re-run after the protocol
            changed), or None.

    Returns:
        (the fields in order: protocol fields first, then template-only ones, then
        confirmed fields the new protocol no longer states; how many were carried over
        from `previous`).
    """
    specs = list(protocol)
    # Each template field joins its best-matching protocol field. Several template
    # fields may join the same one (the CRF row and the SAP row for the same rule).
    joined: dict[int, list[FieldSpec]] = {}
    template_only: list[FieldSpec] = []
    for t in templates or []:
        scores = [same_field(p, t) for p in protocol]
        best = max(range(len(protocol)), key=scores.__getitem__, default=None)
        if best is None or scores[best] == 0:
            template_only.append(t)
        else:
            joined.setdefault(best, []).append(t)
    for li, ts in joined.items():
        p = specs[li]
        sources = {t.source_template for t in ts}
        specs[li] = p.model_copy(
            update={
                "key": ts[0].key,  # the form's own name for the field
                "label": ts[0].label or p.label,
                "found_in": FieldOrigin.BOTH,
                "source_template": sources.pop() if len(sources) == 1 else TemplateSource.BOTH,
                "template_location": "; ".join(
                    t.template_location for t in ts if t.template_location
                ),
                "search_terms": list(
                    dict.fromkeys(p.search_terms + [w for t in ts for w in t.search_terms])
                ),
                "loinc_code": p.loinc_code
                or next((t.loinc_code for t in ts if t.loinc_code), None),
            }
        )
    specs += template_only

    carried = 0
    if previous:
        pairs = _pair(specs, previous)
        for ri, li in pairs.items():
            old, new = previous[ri], specs[li]
            specs[li] = new.model_copy(
                update={
                    "key": old.key,
                    "label": old.label,
                    "description": old.description or new.description,
                    "search_terms": list(dict.fromkeys(old.search_terms + new.search_terms)),
                    "loinc_code": old.loinc_code or new.loinc_code,
                }
            )
        carried = len(pairs)
        for i, old in enumerate(previous):
            if i not in pairs:
                specs.append(
                    old.model_copy(
                        update={"protocol_location": "Not found in this protocol version."}
                    )
                )
    return _unique_keys(specs), carried
