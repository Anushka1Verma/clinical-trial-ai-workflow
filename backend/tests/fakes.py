"""Test doubles and sample files: protocol passages, optional templates, lab feeds, a fake LLM."""

import io
import re

from docx import Document

from concord.pipeline.discovery import DiscoveryAnswer
from concord.pipeline.extraction import ExtractionAnswer
from concord.pipeline.field_spec import DraftSpec
from concord.pipeline.protocol import ParsedProtocol, Passage


def make_docx(heading: str, paragraphs: list[str], table: list[list[str]] | None = None) -> bytes:
    """A small .docx: one heading, some paragraphs, optionally a table."""
    doc = Document()
    doc.add_heading(heading, level=1)
    for p in paragraphs:
        doc.add_paragraph(p)
    if table:
        t = doc.add_table(rows=len(table), cols=len(table[0]))
        for r, row in enumerate(table):
            for c, text in enumerate(row):
                t.cell(r, c).text = text
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# CRF items: [1] paragraph, [2] table header, [3] ALT row, [4] platelets row.
# SAP items: [5] paragraph about creatinine clearance.
CRF_DOCX = make_docx(
    "6 Laboratory safety",
    ["Record the protocol's laboratory rules below."],
    [
        ["Parameter", "Rule", "Action"],
        ["ALT", "____ x ULN", "____"],
        ["Platelets", "< ____", "____"],
    ],
)
SAP_DOCX = make_docx(
    "9 Safety analyses", ["Creatinine clearance discontinuation threshold: ____ mL/min."]
)

DRAFT_SPEC = {
    "fields": [
        {
            "key": "alt_hepatotoxicity_stop",
            "label": "ALT hepatotoxicity rule",
            "source_template": "crf",
            "item_ids": [3],
            "parameter": "ALT",
            "loinc_code": "1742-6",
            "search_terms": ["hepatic toxicity", "ALT", "ULN"],
        },
        {
            "key": "platelets_eligibility",
            "label": "Platelet eligibility",
            "item_ids": [4],
            "parameter": "Platelets",
            "search_terms": ["platelet count", "exclusion"],
        },
        {
            "key": "crcl_discontinue",
            "label": "Creatinine clearance discontinuation",
            "source_template": "sap",
            "item_ids": [5],
            "parameter": "Creatinine clearance",
            "search_terms": ["renal", "creatinine clearance"],
        },
        {"key": "made_up_field", "label": "Not in any template", "item_ids": [999]},
    ]
}

PASSAGES = [
    Passage(
        1,
        "Study drug must be interrupted if ALT > 3 × ULN at any visit. "
        "Resume when ALT ≤ 1.5 × ULN.",
        "6 Safety > 6.2 Hepatic toxicity",
        [45],
    ),
    Passage(
        2, "Platelet count < 100 × 10^9/L at screening.", "4 Eligibility > 4.2 Exclusion", [12]
    ),
    Passage(
        3,
        "Discontinue study drug if creatinine clearance < 30 mL/min.",
        "6 Safety > 6.4 Renal",
        [50],
    ),
]

# What the LLM "finds" in PASSAGES. Keys differ from the template keys on purpose: when
# templates are uploaded, the template's key wins for a field both name. The last one
# cites a passage it was not shown and must be dropped.
DISCOVERED = {
    "fields": [
        {
            "key": "alt_interruption",
            "label": "ALT interruption rule",
            "parameter": "ALT",
            "timepoint": "any",
            "search_terms": ["hepatic toxicity", "interrupted"],
            "passage_ids": [1],
        },
        {
            "key": "platelet_exclusion",
            "label": "Platelet count exclusion",
            "parameter": "Platelet count",
            "timepoint": "any",  # wrong: the Exclusion heading makes it "screening"
            "search_terms": ["platelet count", "screening"],
            "passage_ids": [2],
        },
        {
            "key": "crcl_stop",
            "label": "Creatinine clearance discontinuation",
            "parameter": "Creatinine clearance",
            "timepoint": "any",
            "search_terms": ["renal", "creatinine clearance"],
            "passage_ids": [3],
        },
        {"key": "ghost", "label": "Ghost", "parameter": "Lipase", "passage_ids": [99]},
    ]
}

PROTOCOL_RULES = {
    "alt_hepatotoxicity_stop": [
        {
            "parameter": "ALT",
            "comparator": ">",
            "threshold": 3,
            "threshold_basis": "xULN",
            "timepoint": "any",
            "action": "interrupt_dosing",
            "action_detail": "Resume when ALT ≤ 1.5 × ULN",
            "passage_id": 1,
            "quote": "Study drug must be interrupted if ALT > 3 × ULN at any visit.",
        }
    ],
    "platelets_eligibility": [
        {
            "parameter": "Platelets",
            "comparator": "<",
            "threshold": 100,
            "threshold_basis": "absolute",
            "unit": "10^9/L",
            "timepoint": "screening",
            "action": "exclude",
            "passage_id": 2,
            "quote": "Platelet count < 100 × 10^9/L at screening.",
        }
    ],
    # The LLM "misreads" 30 as 40 and invents a quote: verification must reject it.
    "crcl_discontinue": [
        {
            "parameter": "Creatinine clearance",
            "comparator": "<",
            "threshold": 40,
            "threshold_basis": "absolute",
            "unit": "mL/min",
            "action": "discontinue",
            "passage_id": 3,
            "quote": "Discontinue study drug if creatinine clearance < 40 mL/min.",
        }
    ],
}

LAB_HEADER = (
    "field_key,parameter,comparator,threshold,threshold_basis,action,threshold_high,unit,"
    "timepoint,loinc_code,action_detail\n"
)
LAB_ROWS = {
    "alt": "alt_hepatotoxicity_stop,ALT,>,3,xULN,interrupt_dosing,,,any,1742-6,"
    "resume when ALT <= 1.5 x ULN\n",
    "plt_75": "platelets_eligibility,Platelets,<,75,absolute,exclude,,10^9/L,screening,,\n",
    "plt_100": "platelets_eligibility,Platelets,<,100,absolute,exclude,,x10^9/L,screening,,\n",
    "crcl": "crcl_discontinue,Creatinine clearance,<,30,absolute,discontinue,,mL/min,any,,\n",
}


def lab_csv(*rows: str) -> bytes:
    """A lab feed CSV made of named rows from LAB_ROWS."""
    return (LAB_HEADER + "".join(LAB_ROWS[r] for r in rows)).encode()


class FakeLLM:
    """Answers the Phase 1 questions (protocol fields, template fields, rules) from canned
    data and records every call."""

    def __init__(
        self,
        spec=DRAFT_SPEC,
        rules=PROTOCOL_RULES,
        error: Exception | None = None,
        discovered=DISCOVERED,
    ):
        self.spec = spec
        self.discovered = discovered
        self.rules = rules
        self.error = error
        self.calls: list[str] = []

    def chat_json(self, system, user, schema):
        self.calls.append(schema.__name__)
        if self.error is not None:
            raise self.error
        if schema is DiscoveryAnswer:
            return DiscoveryAnswer.model_validate(self.discovered)
        if schema is DraftSpec:
            return DraftSpec.model_validate(self.spec)
        if schema is ExtractionAnswer:
            key = re.search(r"^Field: (\S+)", user, re.MULTILINE).group(1)
            return ExtractionAnswer.model_validate({"rules": self.rules.get(key, [])})
        raise AssertionError(f"unexpected schema {schema}")

    def embed(self, texts):
        return None


class FakeParser:
    """Returns fixed passages instead of running Docling."""

    def __init__(self, passages=PASSAGES):
        self.passages = passages
        self.calls = 0

    def parse(self, path):
        self.calls += 1
        return ParsedProtocol(document={"name": "fake protocol"}, passages=list(self.passages))
