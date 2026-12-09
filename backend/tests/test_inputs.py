"""Reading the deterministic inputs: lab feed CSV and .docx templates."""

import pytest
from fakes import CRF_DOCX, SAP_DOCX, lab_csv

from concord.contracts import FieldSpec, TemplateSource
from concord.pipeline.lab_feed import LabFeedError, check_lab_feed, read_lab_feed, template_csv
from concord.pipeline.templates import TemplateError, read_docx_template, read_templates


def write(tmp_path, name, data: bytes | str):
    p = tmp_path / name
    p.write_bytes(data if isinstance(data, bytes) else data.encode())
    return p


# ---------------------------------------------------------------- lab feed


def test_reads_valid_rows_with_line_numbers(tmp_path):
    feed = read_lab_feed(write(tmp_path, "l.csv", lab_csv("alt", "plt_100")))
    assert feed.errors == []
    assert [(r.line, r.field_key) for r in feed.rows] == [
        (2, "alt_hepatotoxicity_stop"),
        (3, "platelets_eligibility"),
    ]
    assert feed.rows[1].rule.unit == "x10^9/L" and feed.rows[0].rule.unit is None


def test_accepts_common_spellings(tmp_path):
    csv = (
        "Field_Key, Parameter ,comparator,threshold,threshold_basis,action\n"
        "alt_rule,ALT,≥,3,XULN,Interrupt Dosing\n"
    )
    rule = check_lab_feed(write(tmp_path, "l.csv", "﻿" + csv)).rows[0].rule
    assert (rule.comparator.value, rule.threshold_basis.value, rule.action.value) == (
        ">=",
        "xULN",
        "interrupt_dosing",
    )
    assert rule.timepoint == "any"


def test_reports_every_bad_line(tmp_path):
    csv = (
        "field_key,parameter,comparator,threshold,threshold_basis,action\n"
        "alt_rule,ALT,>,three,xULN,interrupt_dosing\n"
        "Bad Key,ALT,>,3,xULN,interrupt_dosing\n"
        "plt_rule,Platelets,between,1,absolute,exclude\n"
        "ok_rule,ALT,>,3,xULN,interrupt_dosing\n"
    )
    feed = read_lab_feed(write(tmp_path, "l.csv", csv))
    assert len(feed.rows) == 1
    assert feed.errors[0].startswith("Line 2: threshold")
    assert feed.errors[1].startswith("Line 3: field_key")
    assert "threshold_high is required" in feed.errors[2]
    with pytest.raises(LabFeedError):
        check_lab_feed(write(tmp_path, "l.csv", csv))


def test_missing_columns_and_empty_files(tmp_path):
    assert (
        "Missing required column(s): comparator"
        in read_lab_feed(
            write(tmp_path, "a.csv", "field_key,parameter,threshold,threshold_basis,action\n")
        ).errors[0]
    )
    assert read_lab_feed(write(tmp_path, "b.csv", "")).errors


def test_template_csv_is_a_valid_feed(tmp_path):
    assert read_lab_feed(write(tmp_path, "t.csv", template_csv())).errors == []
    spec = [FieldSpec(key="alt_rule", label="ALT", parameter="ALT", loinc_code="1742-6")]
    assert "alt_rule,ALT,,,,,,,,1742-6," in template_csv(spec)


# ---------------------------------------------------------------- templates


def test_docx_items_keep_heading_and_table_context(tmp_path):
    items = read_templates(
        write(tmp_path, "crf.docx", CRF_DOCX), write(tmp_path, "sap.docx", SAP_DOCX)
    )
    assert [i.id for i in items] == [1, 2, 3, 4, 5]
    alt = items[2]
    assert (alt.source, alt.heading, alt.location) == (
        TemplateSource.CRF,
        "6 Laboratory safety",
        "Table 1, row 2",
    )
    assert alt.text == "ALT | ____ x ULN | ____  (columns: Parameter | Rule | Action)"
    assert items[4].source == TemplateSource.SAP
    assert items[4].render().startswith("[5] SAP > 9 Safety analyses: Creatinine clearance")


def test_not_a_docx(tmp_path):
    with pytest.raises(TemplateError):
        read_docx_template(write(tmp_path, "x.docx", b"plain text"), TemplateSource.CRF)
