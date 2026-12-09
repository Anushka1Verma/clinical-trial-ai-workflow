"""Build the field spec: which lab-rule fields the CRF and SAP templates need.

Flow:
    template items (templates.py)  --batches-->  LLM  -->  draft fields
    draft fields  --merge by key, drop ones not tied to a real item-->  FieldSpec list

A person then reviews and confirms the list (API: /field-spec). A confirmed spec
is reused for every later run and for other workflows with the same templates,
identified by `template_fingerprint`.
"""

import hashlib
import logging
import re

from pydantic import BaseModel, Field

from concord.contracts import FieldSpec, TemplateSource
from concord.llm import LLM
from concord.pipeline.templates import TemplateItem

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """\
You help set up a clinical trial data pipeline. You are given numbered items from a
trial's CRF template and SAP template (paragraphs and table rows).

Find every place where the templates need a LABORATORY SAFETY RULE taken from the
protocol: a lab parameter with a limit or threshold and what happens when it is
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


def template_fingerprint(crf_sha256: str, sap_sha256: str) -> str:
    """Identify a CRF + SAP template pair by their file hashes.

    Two workflows with the same fingerprint used byte-identical templates, so a field
    spec confirmed for one can be reused by the other.

    Args:
        crf_sha256: SHA-256 of the CRF template file.
        sap_sha256: SHA-256 of the SAP template file.

    Returns:
        A 64-character hex digest.
    """
    return hashlib.sha256(f"crf:{crf_sha256}|sap:{sap_sha256}".encode()).hexdigest()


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
                source_template=source,
                template_location=location,
                parameter=d.parameter.strip(),
                loinc_code=(d.loinc_code or "").strip() or None,
                search_terms=[t.strip() for t in d.search_terms if t.strip()],
                timepoint=d.timepoint.strip(),
            )
        )
    return specs


def build_field_spec(items: list[TemplateItem], llm: LLM, batch_size: int = 60) -> list[FieldSpec]:
    """Ask the LLM which template items are lab-rule fields, and return the field spec.

    Args:
        items: All items from both templates (templates.read_templates).
        llm: The language model client.
        batch_size: Items per LLM call; long templates take several calls.

    Returns:
        The draft field spec, ready for a person to review and confirm.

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
