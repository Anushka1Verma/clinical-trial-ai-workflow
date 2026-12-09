"""Build synthetic study inputs for protocol APD334-302 (ELEVATE UC 12, etrasimod).

The protocol PDF is real (posted on ClinicalTrials.gov, NCT03996369). The lab feed, the
optional CRF and SAP templates, and the reviewed field spec are SYNTHETIC: written for
this demo so the whole Phase 1 flow can run on a real protocol. The protocol defines the
fields; the templates are an add-on (run_phase1.py --no-templates runs without them).

The lab feed deliberately disagrees with the protocol in a few places, so the run shows
each kind of ticket:

    alt_ast_eligibility     lab still has the pre-Amendment-3 limit (<= 3 x ULN, now
                            2 x ULN; see the protocol's summary of changes, page 110)
                            -> RULE_MISMATCH on the threshold
    lymphocyte_eligibility  lab writes 800 cells/uL, protocol 0.8 x 10^9/L
                            -> should MATCH after unit conversion
    hemoglobin_eligibility  lab writes 80 g/L, protocol 8 g/dL -> should MATCH
    hba1c_exclusion         not in the lab feed -> MISSING_IN_LAB_FEED
    crcl_eligibility        the CRF asks for creatinine clearance, the protocol uses
                            eGFR instead -> MISSING_IN_PROTOCOL

Usage (from backend/):
    python scripts/make_samples.py            # writes samples/apd334-302/
"""

import csv
import json
from pathlib import Path

from docx import Document
from docx.shared import Pt

OUT = Path(__file__).resolve().parents[1] / "samples" / "apd334-302"


def table(doc: Document, rows: list[list[str]]) -> None:
    """Add a bordered table whose first row is the header.

    Args:
        doc: The document to add to.
        rows: Header row first, then data rows (all the same length).
    """
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    t.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            t.cell(r, c).text = text
            if r == 0:
                for run in t.cell(r, c).paragraphs[0].runs:
                    run.bold = True


def base_doc(title: str, subtitle: str) -> Document:
    """A document with the study title block every template starts with."""
    doc = Document()
    doc.styles["Normal"].font.size = Pt(10)
    doc.add_heading(title, level=0)
    doc.add_paragraph(subtitle)
    doc.add_paragraph("Protocol: APD334-302 (ELEVATE UC 12)    Version: Template 0.1 (synthetic)")
    return doc


def make_crf(path: Path) -> None:
    """Write the CRF template: forms with blanks the protocol's lab rules must fill.

    Includes non-lab forms (demographics, vital signs, ECG) on purpose, so the field
    spec step has to ignore them.
    """
    doc = base_doc("Case Report Form Template", "Laboratory and eligibility forms")

    doc.add_heading("1 Demographics", level=1)
    table(
        doc,
        [
            ["Item", "Format", "Notes"],
            ["Date of birth", "DD-MMM-YYYY", "Partial dates allowed"],
            ["Sex", "Male / Female", ""],
            ["Race", "Checklist", "Per CDISC terminology"],
        ],
    )

    doc.add_heading("2 Vital signs", level=1)
    doc.add_paragraph("Record sitting heart rate and blood pressure at each visit.")

    doc.add_heading("3 Eligibility laboratory checks (Screening)", level=1)
    doc.add_paragraph(
        "For each test, enter the protocol's eligibility limit. A screening result "
        "outside the limit makes the subject ineligible."
    )
    doc.add_heading("3.1 Hematology", level=2)
    table(
        doc,
        [
            ["Test", "Unit", "Eligibility limit", "Consequence"],
            ["White blood cell count", "10^9/L", "____", "____"],
            ["Absolute neutrophil count (ANC)", "10^9/L", "____", "____"],
            ["Lymphocyte count", "10^9/L", "____", "____"],
            ["Platelet count", "10^9/L", "____", "____"],
            ["Hemoglobin", "g/dL", "____", "____"],
        ],
    )
    doc.add_heading("3.2 Chemistry", level=2)
    table(
        doc,
        [
            ["Test", "Unit", "Eligibility limit", "Consequence"],
            ["Total bilirubin", "x ULN", "____", "____"],
            ["ALT / AST", "x ULN", "____", "____"],
            ["Creatinine clearance", "mL/min", "____", "____"],
            ["Hemoglobin A1c", "%", "____", "____"],
        ],
    )

    doc.add_heading("4 ECG", level=1)
    doc.add_paragraph("Record PR interval and QTcF from the central ECG reading.")

    doc.add_heading("5 On-treatment laboratory safety", level=1)
    doc.add_heading("5.1 Liver test monitoring", level=2)
    doc.add_paragraph(
        "Liver injury stopping rules: ALT or AST above ____ x ULN requires ____ "
        "of study treatment. List every stopping condition the protocol defines."
    )
    doc.add_heading("5.2 Neutrophil and lymphocyte monitoring", level=2)
    table(
        doc,
        [
            ["Test", "Unit", "Limit during treatment", "Action", "Restart condition"],
            ["ANC", "cells/uL", "____", "____", "n/a"],
            ["Absolute lymphocyte count (ALC)", "cells/uL", "____", "____", "____"],
        ],
    )

    doc.add_heading("6 Investigator signature", level=1)
    doc.add_paragraph("I confirm the data on these forms are complete and accurate.")
    doc.save(path)


def make_sap(path: Path) -> None:
    """Write the SAP template: analysis sections that reuse some of the same limits."""
    doc = base_doc("Statistical Analysis Plan Template", "Safety analysis sections")

    doc.add_heading("9 Safety analyses", level=1)
    doc.add_heading("9.1 Analysis populations", level=2)
    doc.add_paragraph("The safety set includes all randomized subjects who received study drug.")

    doc.add_heading("9.4 Laboratory data", level=2)
    doc.add_paragraph(
        "Laboratory values will be summarized by visit with change from baseline. "
        "Subjects meeting the protocol's limits below will be listed."
    )
    table(
        doc,
        [
            ["Category", "Definition", "Source"],
            ["Low lymphocyte count during treatment", "ALC < ____ cells/uL", "Protocol"],
            ["Potential drug-induced liver injury", "ALT or AST > ____ x ULN", "Protocol"],
            ["Low neutrophil count during treatment", "ANC < ____ cells/uL", "Protocol"],
        ],
    )
    doc.add_heading("9.6 Vital signs and ECG", level=2)
    doc.add_paragraph("Heart rate and QTcF will be summarized by visit.")
    doc.save(path)


# The field spec as a reviewer would confirm it (what the LLM draft is compared to).
REVIEWED_SPEC = [
    (
        "wbc_eligibility",
        "WBC eligibility limit",
        "crf",
        "White blood cell count",
        "6690-2",
        ["white blood cell count", "WBC", "inclusion criteria", "hematological function"],
    ),
    (
        "anc_eligibility",
        "ANC eligibility limit",
        "crf",
        "Absolute neutrophil count",
        "751-8",
        ["absolute neutrophil count", "ANC", "inclusion criteria", "hematological function"],
    ),
    (
        "lymphocyte_eligibility",
        "Lymphocyte count eligibility limit",
        "crf",
        "Lymphocyte count",
        "731-0",
        ["lymphocyte count", "inclusion criteria", "hematological function"],
    ),
    (
        "platelet_eligibility",
        "Platelet eligibility limit",
        "crf",
        "Platelet count",
        "777-3",
        ["platelet count", "inclusion criteria", "hematological function"],
    ),
    (
        "hemoglobin_eligibility",
        "Hemoglobin eligibility limit",
        "crf",
        "Hemoglobin",
        "718-7",
        ["hemoglobin", "g/dL", "inclusion criteria", "hematological function"],
    ),
    (
        "bilirubin_eligibility",
        "Total bilirubin eligibility limit",
        "crf",
        "Total bilirubin",
        "1975-2",
        ["total bilirubin", "upper limit of normal", "hepatic function"],
    ),
    (
        "alt_ast_eligibility",
        "ALT/AST eligibility limit",
        "crf",
        "ALT",
        None,
        ["ALT", "AST", "aminotransferase", "ULN", "hepatic function", "inclusion criteria"],
    ),
    (
        "crcl_eligibility",
        "Creatinine clearance eligibility limit",
        "crf",
        "Creatinine clearance",
        "2164-2",
        ["creatinine clearance", "renal function", "mL/min"],
    ),
    (
        "hba1c_exclusion",
        "HbA1c exclusion limit",
        "crf",
        "Hemoglobin A1c",
        "4548-4",
        ["HbA1c", "hemoglobin A1c", "uncontrolled diabetes", "exclusion criteria"],
    ),
    (
        "liver_injury_stopping",
        "Liver injury stopping rules",
        "both",
        "ALT",
        None,
        ["drug induced liver injury", "ALT or AST", "ULN", "discontinued", "total bilirubin"],
    ),
    (
        "anc_on_treatment",
        "ANC limit during treatment",
        "both",
        "Absolute neutrophil count",
        "751-8",
        ["ANC", "cells/uL", "Medical Monitor", "neutrophil", "serious infection"],
    ),
    (
        "alc_interruption",
        "ALC interruption rule",
        "both",
        "Absolute lymphocyte count",
        "731-0",
        ["ALC", "lymphocyte count", "cells/uL", "interrupted", "reinitiated"],
    ),
]

# What the (synthetic) central lab system is configured with. Same columns as
# docs/lab-feed-format.md.
LAB_FEED = [
    # field_key, parameter, comparator, threshold, basis, action, high, unit, timepoint,
    # loinc, detail
    (
        "wbc_eligibility",
        "White blood cell count",
        "<",
        "3.5",
        "absolute",
        "exclude",
        "",
        "10^9/L",
        "screening",
        "",
        "",
    ),
    (
        "anc_eligibility",
        "Absolute neutrophil count",
        "<",
        "1.5",
        "absolute",
        "exclude",
        "",
        "10^9/L",
        "screening",
        "",
        "",
    ),
    # Same limit as the protocol, written in other units: must match after conversion.
    (
        "lymphocyte_eligibility",
        "Lymphocyte count",
        "<",
        "800",
        "absolute",
        "exclude",
        "",
        "cells/uL",
        "screening",
        "",
        "",
    ),
    (
        "platelet_eligibility",
        "Platelet count",
        "<",
        "100",
        "absolute",
        "exclude",
        "",
        "10^9/L",
        "screening",
        "",
        "",
    ),
    (
        "hemoglobin_eligibility",
        "Hemoglobin",
        "<",
        "80",
        "absolute",
        "exclude",
        "",
        "g/L",
        "screening",
        "",
        "",
    ),
    (
        "bilirubin_eligibility",
        "Total bilirubin",
        ">",
        "1.5",
        "xULN",
        "exclude",
        "",
        "",
        "screening",
        "",
        "",
    ),
    # Planted: the pre-Amendment-3 limit.
    ("alt_ast_eligibility", "ALT", ">", "3", "xULN", "exclude", "", "", "screening", "", ""),
    ("alt_ast_eligibility", "AST", ">", "3", "xULN", "exclude", "", "", "screening", "", ""),
    # Planted: the protocol uses eGFR, not creatinine clearance.
    (
        "crcl_eligibility",
        "Creatinine clearance",
        "<",
        "30",
        "absolute",
        "exclude",
        "",
        "mL/min",
        "screening",
        "",
        "",
    ),
    # Planted: hba1c_exclusion has no row.
    ("liver_injury_stopping", "ALT", ">", "8", "xULN", "discontinue", "", "", "any", "", ""),
    ("liver_injury_stopping", "AST", ">", "8", "xULN", "discontinue", "", "", "any", "", ""),
    (
        "liver_injury_stopping",
        "ALT",
        ">",
        "5",
        "xULN",
        "discontinue",
        "",
        "",
        "any",
        "",
        "for > 2 weeks",
    ),
    (
        "liver_injury_stopping",
        "AST",
        ">",
        "5",
        "xULN",
        "discontinue",
        "",
        "",
        "any",
        "",
        "for > 2 weeks",
    ),
    (
        "anc_on_treatment",
        "Absolute neutrophil count",
        "<",
        "1000",
        "absolute",
        "monitor",
        "",
        "cells/uL",
        "any",
        "",
        "monitor closely for serious infection",
    ),
    (
        "alc_interruption",
        "Absolute lymphocyte count",
        "<",
        "200",
        "absolute",
        "interrupt_dosing",
        "",
        "cells/uL",
        "any",
        "",
        "re-initiate only when ALC > 500 cells/uL",
    ),
]

# What each field needs, as the reviewer writes it (the extraction step shows this to
# the model, so it says which kind of rule: screening eligibility or on-treatment).
DESCRIPTIONS = {
    "wbc_eligibility": "Screening eligibility limit for white blood cell count.",
    "anc_eligibility": "Screening eligibility limit for absolute neutrophil count.",
    "lymphocyte_eligibility": "Screening eligibility limit for lymphocyte count.",
    "platelet_eligibility": "Screening eligibility limit for platelet count.",
    "hemoglobin_eligibility": "Screening eligibility limit for hemoglobin.",
    "bilirubin_eligibility": "Screening eligibility limit for total bilirubin.",
    "alt_ast_eligibility": "Screening eligibility limit for ALT and AST "
    "(not the on-treatment liver stopping rules).",
    "crcl_eligibility": "Screening eligibility limit for creatinine clearance.",
    "hba1c_exclusion": "Screening exclusion limit for hemoglobin A1c.",
    "liver_injury_stopping": "During treatment: ALT/AST levels at which study treatment "
    "must be discontinued for suspected drug-induced liver injury.",
    "anc_on_treatment": "During treatment: the ANC level reported by the unblinded Medical "
    "Monitor and what the Investigator must do (not the screening limit).",
    "alc_interruption": "During treatment: the ALC level at which study treatment is "
    "interrupted, and when it may be re-initiated.",
}

# Where each reviewed field sits in the templates (shown to the reviewer).
LOCATIONS = {
    "wbc_eligibility": "CRF 3.1 Hematology, Table 2 row 2",
    "anc_eligibility": "CRF 3.1 Hematology, Table 2 row 3",
    "lymphocyte_eligibility": "CRF 3.1 Hematology, Table 2 row 4",
    "platelet_eligibility": "CRF 3.1 Hematology, Table 2 row 5",
    "hemoglobin_eligibility": "CRF 3.1 Hematology, Table 2 row 6",
    "bilirubin_eligibility": "CRF 3.2 Chemistry, Table 3 row 2",
    "alt_ast_eligibility": "CRF 3.2 Chemistry, Table 3 row 3",
    "crcl_eligibility": "CRF 3.2 Chemistry, Table 3 row 4",
    "hba1c_exclusion": "CRF 3.2 Chemistry, Table 3 row 5",
    "liver_injury_stopping": "CRF 5.1 Liver test monitoring; SAP 9.4 Table 1 row 3",
    "anc_on_treatment": "CRF 5.2 Table 4 row 2; SAP 9.4 Table 1 row 4",
    "alc_interruption": "CRF 5.2 Table 4 row 3; SAP 9.4 Table 1 row 2",
}

LAB_COLUMNS = [
    "field_key",
    "parameter",
    "comparator",
    "threshold",
    "threshold_basis",
    "action",
    "threshold_high",
    "unit",
    "timepoint",
    "loinc_code",
    "action_detail",
]


def main() -> None:
    """Write all sample files to samples/apd334-302/."""
    OUT.mkdir(parents=True, exist_ok=True)
    make_crf(OUT / "crf_template.docx")
    make_sap(OUT / "sap_template.docx")

    with (OUT / "lab_feed.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(LAB_COLUMNS)
        writer.writerows(LAB_FEED)

    spec = [
        {
            "key": key,
            "label": label,
            "description": DESCRIPTIONS[key],
            # creatinine clearance is asked for by the templates but the protocol uses eGFR
            "found_in": "template" if key == "crcl_eligibility" else "both",
            "source_template": source,
            "template_location": LOCATIONS[key],
            "parameter": parameter,
            "loinc_code": loinc,
            "search_terms": terms,
            "timepoint": "screening" if key.endswith(("_eligibility", "_exclusion")) else "any",
        }
        for key, label, source, parameter, loinc, terms in REVIEWED_SPEC
    ]
    (OUT / "field_spec_reviewed.json").write_text(
        json.dumps({"fields": spec}, indent=2), encoding="utf-8"
    )
    print(f"Wrote samples to {OUT}")


if __name__ == "__main__":
    main()
