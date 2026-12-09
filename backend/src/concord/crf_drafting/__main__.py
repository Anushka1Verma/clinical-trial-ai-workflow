"""Fill the APD334-302 screening tables in a copy of the CRF template."""

import argparse
import hashlib
import io
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from docx import Document
from docx.oxml import OxmlElement


HEADERS = ("Test", "Unit", "Eligibility limit", "Consequence")
SCREENING_FIELDS = {
    "White blood cell count": "wbc_eligibility",
    "Absolute neutrophil count (ANC)": "anc_eligibility",
    "Lymphocyte count": "lymphocyte_eligibility",
    "Platelet count": "platelet_eligibility",
    "Hemoglobin": "hemoglobin_eligibility",
    "Total bilirubin": "bilirubin_eligibility",
    "ALT / AST": "alt_ast_eligibility",
    "Creatinine clearance": "crcl_eligibility",
    "Hemoglobin A1c": "hba1c_exclusion",
}
COMPARATORS = {"<": "<", "<=": "≤", ">": ">", ">=": "≥", "=": "=", "==": "="}


def replace_text(paragraph, old, new):
    """Replace a placeholder in the sample template without resetting its style."""
    for run in paragraph.runs:
        if old in run.text:
            run.text = run.text.replace(old, new, 1)
            return
    raise ValueError(f"Expected template text {old!r} was not found in {paragraph.text!r}")


def reviewed_screening_rule(field, template_unit):
    """Return the one rule this table row can express, or a review reason."""
    if field["status"] == "bypassed":
        return None, "Bypassed in Phase 1"
    rules = field["rules"] or []
    if field["status"] not in ("matched", "corrected") or len(rules) != 1:
        return None, "Review rule grouping" if len(rules) > 1 else "Confirm rule"
    rule = rules[0]
    expected_unit = "x ULN" if rule["threshold_basis"] == "xULN" else rule["unit"]
    if (
        rule["timepoint"] != "screening"
        or rule["action"] != "exclude"
        or rule["action_detail"]
        or rule["comparator"] not in COMPARATORS
        or rule["threshold"] is None
        or rule["threshold_high"] is not None
        or expected_unit != template_unit
    ):
        return None, "Review rule and unit"
    return rule, ""


def source_label(field):
    """Cite the selected source and retain the Phase 1 ticket reference."""
    evidence = field["evidence"]
    references = []
    source = field["source"]
    if source in ("protocol", "both"):
        pages = sorted({item["page"] for item in evidence.get("protocol", []) if item.get("page")})
        if pages:
            references.append("Protocol p. " + ", ".join(map(str, pages)))
    if source in ("lab_feed", "both"):
        lines = sorted({item["line"] for item in evidence.get("lab_feed", []) if item.get("line")})
        if lines:
            references.append("Lab line " + ", ".join(map(str, lines)))
    if field["ticket"]:
        references.append(field["ticket"])
    return "\n".join(references)


def draft_screening_tables(doc, fields):
    """Populate the screening rows and keep unresolved limits visibly blank."""
    seen = set()
    filled = 0
    for table in doc.tables:
        if tuple(cell.text for cell in table.rows[0].cells) != HEADERS:
            continue
        table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for row in table.rows:
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for label, unit, limit, consequence in (row.cells for row in table.rows[1:]):
            key = SCREENING_FIELDS.get(label.text)
            if key is None or key in seen or key not in fields:
                raise ValueError(f"Unexpected, duplicate or unmapped screening row: {label.text}")
            seen.add(key)
            field = fields[key]
            rule, reason = reviewed_screening_rule(field, unit.text)
            if rule:
                replace_text(limit.paragraphs[0], "____", (
                    f"{COMPARATORS[rule['comparator']]} {rule['threshold']:g}"
                ))
                message = "Exclusion criterion"
                filled += 1
            else:
                message = reason
            reference = source_label(field)
            replace_text(consequence.paragraphs[0], "____", "\n".join(filter(None, (message, reference))))

    if seen != set(SCREENING_FIELDS.values()):
        raise ValueError("The sample screening tables are incomplete")
    return filled, len(seen) - filled


def optional_intro():
    """Draft a generic reviewer cue using Concord's configurable model client."""
    from pydantic import BaseModel, Field

    from concord.llm import get_llm

    class ReviewerCue(BaseModel):
        text: str = Field(min_length=1, max_length=240)

    response = get_llm().chat_json(
        "Write one short, non-clinical reviewer cue for a draft case report form. "
        "Do not include measurements, thresholds, clinical actions, or approval claims.",
        "Ask the reviewer to confirm flagged blanks against the source before finalizing.",
        ReviewerCue,
    )
    return response.text.strip()


def write_draft(dataset_path, template_path, output_path, *, llm_intro=False):
    dataset = json.loads(dataset_path.read_text(encoding="utf-8-sig"))
    template = template_path.read_bytes()
    source = dataset["source_files"]["crf_template"]
    if hashlib.sha256(template).hexdigest() != source["sha256"]:
        raise ValueError("The template differs from the one used in this Phase 1 dataset")
    if output_path.resolve() in (template_path.resolve(), dataset_path.resolve()):
        raise ValueError("Use a separate output path for the draft")
    fields = {field["key"]: field for field in dataset["fields"]}
    if len(fields) != len(dataset["fields"]):
        raise ValueError("Duplicate field keys in the Phase 1 dataset")

    doc = Document(io.BytesIO(template))
    filled, flagged = draft_screening_tables(doc, fields)
    replace_text(doc.paragraphs[0], "Case Report Form Template", "Draft Case Report Form")
    doc.paragraphs[1].insert_paragraph_before(
        "For study-team review. This draft covers screening laboratory rules."
    )
    screening_note = next(p for p in doc.paragraphs if p.text.startswith("For each test, enter"))
    replace_text(
        screening_note, screening_note.text,
        "The limits below show when a screening exclusion criterion is met. "
        "Review flagged rows against the protocol before finalizing the form.",
    )
    safety = next(p for p in doc.paragraphs if p.text == "5.1 Liver test monitoring")
    safety.insert_paragraph_before("On-treatment sections remain in the template for manual completion.")
    if llm_intro:
        cue = optional_intro()
        if cue:
            doc.paragraphs[2].insert_paragraph_before("AI reviewer cue (draft): " + cue)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output_path.parent, suffix=".docx", delete=False) as temp:
        staged = Path(temp.name)
    try:
        doc.save(staged)
        staged.replace(output_path)
    finally:
        staged.unlink(missing_ok=True)
    return filled, flagged


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--template", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--llm-intro", action="store_true", help="Draft a generic reviewer cue with the configured LLM")
    args = parser.parse_args()
    try:
        filled, flagged = write_draft(args.dataset, args.template, args.out, llm_intro=args.llm_intro)
    except (OSError, KeyError, ValueError, RuntimeError) as error:
        parser.exit(1, f"CRF drafting failed: {error}\n")
    print(f"Draft saved to {args.out}. Screening rows filled: {filled}. Flagged: {flagged}.")


if __name__ == "__main__":
    main()
