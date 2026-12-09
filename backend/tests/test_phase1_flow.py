"""End-to-end Phase 1 through the HTTP API and the worker, with a fake LLM and parser."""

import pytest
from fakes import CRF_DOCX, SAP_DOCX, FakeLLM, FakeParser, lab_csv

from concord.config import get_settings
from concord.llm import LLMError, set_llm
from concord.pipeline.protocol import set_parser
from concord.worker import run_until_idle

API = "/api/v1"
PDF = b"%PDF-1.4 fake protocol"


def files(lab: bytes, templates: bool = True):
    """The upload set: protocol and lab feed, plus the optional templates."""
    upload = {"protocol": ("protocol.pdf", PDF), "lab_feed": ("labs.csv", lab)}
    if templates:
        upload |= {"crf_template": ("crf.docx", CRF_DOCX), "sap_template": ("sap.docx", SAP_DOCX)}
    return upload


@pytest.fixture
def fake_llm():
    llm = FakeLLM()
    set_llm(llm)
    return llm


@pytest.fixture
def fake_parser():
    parser = FakeParser()
    set_parser(parser)
    return parser


def new_workflow(client, upload) -> int:
    r = client.post(
        f"{API}/workflows", json={"protocol_number": "ONC-204", "title": "KRAS, Phase II"}
    )
    assert r.status_code == 201, r.text
    wf_id = r.json()["id"]
    for kind, (name, data) in upload.items():
        r = client.put(f"{API}/workflows/{wf_id}/files/{kind}", files={"file": (name, data)})
        assert r.status_code == 200, r.text
    return wf_id


def state(client, wf_id):
    wf = client.get(f"{API}/workflows/{wf_id}").json()
    return wf["stage"], wf["status"]


def start_and_confirm(client, wf_id):
    """Start Phase 1, let the worker draft the spec, confirm it, run extraction + check."""
    assert client.post(f"{API}/workflows/{wf_id}/start").status_code == 202
    run_until_idle()
    assert state(client, wf_id) == ("field_spec", "needs_review")
    assert client.post(f"{API}/workflows/{wf_id}/field-spec/confirm").status_code == 200
    run_until_idle()


def test_full_phase1_flow_to_validated_dataset(client, fake_llm, fake_parser):
    wf_id = new_workflow(client, files(lab_csv("alt", "plt_75", "crcl")))

    # 1. Field spec: found in the protocol, matched with the templates. The template's
    #    key is kept for a field both name; made-up fields (no passage / no template
    #    item behind them) are dropped.
    client.post(f"{API}/workflows/{wf_id}/start")
    run_until_idle()
    assert state(client, wf_id) == ("field_spec", "needs_review")
    spec = client.get(f"{API}/workflows/{wf_id}/field-spec").json()
    assert [f["key"] for f in spec["fields"]] == [
        "alt_hepatotoxicity_stop",
        "platelets_eligibility",
        "crcl_discontinue",
    ]
    assert spec["confirmed_at"] is None
    assert spec["fields"][0]["template_location"].startswith("CRF > 6 Laboratory safety > Table 1")
    assert spec["fields"][2]["source_template"] == "sap"
    assert {f["found_in"] for f in spec["fields"]} == {"both"}
    assert spec["fields"][0]["protocol_location"] == "p. 45 (6 Safety > 6.2 Hepatic toxicity)"
    # The protocol's "Exclusion" heading decides the timepoint, not the LLM's "any".
    assert spec["fields"][1]["timepoint"] == "screening"

    # 2. Confirm -> extraction -> consistency check.
    assert client.post(f"{API}/workflows/{wf_id}/field-spec/confirm").status_code == 200
    run_until_idle()
    assert state(client, wf_id) == ("consistency_check", "needs_review")
    assert fake_parser.calls == 1

    extracted = client.get(f"{API}/workflows/{wf_id}/extracted").json()
    crcl_protocol = [
        e for e in extracted if e["field_key"] == "crcl_discontinue" and e["source"] == "protocol"
    ]
    assert crcl_protocol[0]["verified"] is False
    assert "Quote not found" in crcl_protocol[0]["note"]

    # ALT agrees (despite ≤/× vs <=/x in the action detail).
    fields = {f["field_key"]: f for f in client.get(f"{API}/workflows/{wf_id}/fields").json()}
    assert fields["alt_hepatotoxicity_stop"]["status"] == "matched"
    assert fields["alt_hepatotoxicity_stop"]["evidence"]["protocol"][0]["page"] == 45

    tickets = {t["field_key"]: t for t in client.get(f"{API}/workflows/{wf_id}/tickets").json()}
    assert set(tickets) == {"platelets_eligibility", "crcl_discontinue"}
    plt = tickets["platelets_eligibility"]
    assert plt["reason"] == "rule_mismatch"
    assert plt["differences"] == [
        {"pair": 0, "part": "threshold", "protocol": "100 10^9/L", "lab": "75 10^9/L"}
    ]
    crcl = tickets["crcl_discontinue"]
    assert crcl["reason"] == "missing_in_protocol"  # the only protocol rule was unverified
    assert crcl["protocol_rules"][0]["verified"] is False

    # Dataset not written yet; the preview shows what is pending.
    assert client.get(f"{API}/workflows/{wf_id}/dataset").status_code == 404
    preview = client.get(f"{API}/workflows/{wf_id}/dataset/preview").json()
    assert preview["summary"]["matched"] == 1

    # 3. Review: accept the protocol's platelet rule, bypass creatinine clearance.
    r = client.post(
        f"{API}/tickets/{plt['id']}/resolve",
        json={"action": "use_protocol", "reason": "Lab feed has the old threshold."},
    )
    assert r.status_code == 200, r.text
    assert state(client, wf_id) == ("consistency_check", "needs_review")
    r = client.post(
        f"{API}/tickets/{crcl['id']}/resolve",
        json={"action": "bypass", "reason": "Renal rule under query with the sponsor."},
    )
    assert r.status_code == 200 and r.json()["status"] == "bypassed"

    # 4. Phase 1 done: validated dataset written, workflow waits for CRF generation.
    assert state(client, wf_id) == ("crf_generation", "waiting")
    data = client.get(f"{API}/workflows/{wf_id}/dataset").json()
    assert data["summary"] == {"matched": 1, "corrected": 1, "bypassed": 1, "total": 3}
    by_key = {f["key"]: f for f in data["fields"]}
    assert by_key["crcl_discontinue"]["rules"] is None
    assert by_key["platelets_eligibility"]["rules"][0]["threshold"] == 100
    assert by_key["platelets_eligibility"]["resolution"]["action"] == "use_protocol"

    kinds = {a["kind"] for a in client.get(f"{API}/workflows/{wf_id}/artifacts").json()}
    assert kinds == {"protocol_json", "protocol_passages", "validated_dataset"}
    events = {e["type"] for e in client.get(f"{API}/workflows/{wf_id}/events").json()}
    assert {
        "field_spec.drafted",
        "field_spec.confirmed",
        "ticket.resolved",
        "phase1.completed",
    } <= events
    titles = [n["title"] for n in client.get(f"{API}/notifications").json()]
    assert "ONC-204 needs your review" in titles
    assert "ONC-204 moved to CRF generation" in titles


def test_correct_requires_rules_and_uses_them(client, fake_llm, fake_parser):
    wf_id = new_workflow(client, files(lab_csv("alt", "plt_75", "crcl")))
    start_and_confirm(client, wf_id)
    t = next(
        t
        for t in client.get(f"{API}/workflows/{wf_id}/tickets").json()
        if t["field_key"] == "crcl_discontinue"
    )
    r = client.post(
        f"{API}/tickets/{t['id']}/resolve", json={"action": "correct", "reason": "Amendment 2"}
    )
    assert r.status_code == 422

    rule = {
        "parameter": "Creatinine clearance",
        "comparator": "<",
        "threshold": 30,
        "threshold_basis": "absolute",
        "unit": "mL/min",
        "action": "discontinue",
    }
    r = client.post(
        f"{API}/tickets/{t['id']}/resolve",
        json={"action": "correct", "reason": "Amendment 2, section 6.4", "rules": [rule]},
    )
    assert r.status_code == 200, r.text
    field = next(
        f
        for f in client.get(f"{API}/workflows/{wf_id}/fields").json()
        if f["field_key"] == "crcl_discontinue"
    )
    assert (field["status"], field["source"], field["rules"][0]["threshold"]) == (
        "corrected",
        "reviewer",
        30,
    )
    # A resolved ticket can't be resolved again; reasons are required.
    again = client.post(
        f"{API}/tickets/{t['id']}/resolve", json={"action": "bypass", "reason": "again"}
    )
    assert again.status_code == 409


def test_rerun_after_fixing_the_lab_feed_reuses_the_spec(client, fake_llm, fake_parser):
    wf_id = new_workflow(client, files(lab_csv("alt", "plt_75", "crcl")))
    start_and_confirm(client, wf_id)
    first = client.get(f"{API}/workflows/{wf_id}/tickets").json()
    assert len(first) == 2

    # Can't re-upload while running; can now (needs_review).
    r = client.put(
        f"{API}/workflows/{wf_id}/files/lab_feed",
        files={"file": ("labs.csv", lab_csv("alt", "plt_100", "crcl"))},
    )
    assert r.status_code == 200
    r = client.post(f"{API}/workflows/{wf_id}/rerun")
    assert r.status_code == 202 and r.json()["run_no"] == 2
    run_until_idle()

    # Protocol and templates unchanged: no new spec draft, no new parse, straight to
    # extraction and check.
    assert fake_llm.calls.count("DiscoveryAnswer") == 1
    assert fake_llm.calls.count("DraftSpec") == 1
    assert fake_parser.calls == 1
    assert state(client, wf_id) == ("consistency_check", "needs_review")
    old = client.get(f"{API}/workflows/{wf_id}/tickets?run=1").json()
    assert {t["status"] for t in old} == {"superseded"}
    new = client.get(f"{API}/workflows/{wf_id}/tickets").json()
    assert [t["field_key"] for t in new] == ["crcl_discontinue"]  # platelets now agree
    assert new[0]["previous_ticket_id"] == next(
        t["id"] for t in old if t["field_key"] == "crcl_discontinue"
    )


def test_second_workflow_with_same_files_reuses_confirmed_spec(client, fake_llm, fake_parser):
    first = new_workflow(client, files(lab_csv("alt", "plt_100", "crcl")))
    start_and_confirm(client, first)

    second = new_workflow(client, files(lab_csv("alt", "plt_100", "crcl")))
    client.post(f"{API}/workflows/{second}/start")
    run_until_idle()
    spec = client.get(f"{API}/workflows/{second}/field-spec").json()
    assert spec["reused_from_workflow_id"] == first
    assert {f["origin"] for f in spec["fields"]} == {"reused"}
    assert fake_llm.calls.count("DiscoveryAnswer") == 1
    assert fake_llm.calls.count("DraftSpec") == 1
    assert state(client, second) == ("consistency_check", "needs_review")


def test_field_spec_can_be_edited_before_confirming(client, fake_llm, fake_parser):
    wf_id = new_workflow(client, files(lab_csv("alt", "plt_100", "crcl")))
    assert client.post(f"{API}/workflows/{wf_id}/field-spec/confirm").status_code == 409
    client.post(f"{API}/workflows/{wf_id}/start")
    run_until_idle()

    spec = client.get(f"{API}/workflows/{wf_id}/field-spec").json()["fields"]
    keep = [f for f in spec if f["key"] == "alt_hepatotoxicity_stop"]
    r = client.put(f"{API}/workflows/{wf_id}/field-spec", json={"fields": keep})
    assert r.status_code == 200 and r.json()["fields"][0]["origin"] == "edited"
    bad = client.put(
        f"{API}/workflows/{wf_id}/field-spec", json={"fields": [{**keep[0], "key": "Bad Key"}]}
    )
    assert bad.status_code == 422

    client.post(f"{API}/workflows/{wf_id}/field-spec/confirm")
    run_until_idle()
    # Only ALT was requested, and it matches; the lab feed's other keys are reported.
    assert state(client, wf_id) == ("crf_generation", "waiting")
    done = next(
        e
        for e in client.get(f"{API}/workflows/{wf_id}/events").json()
        if e["type"] == "consistency.completed"
    )
    assert done["payload"]["unknown_lab_field_keys"] == [
        "crcl_discontinue",
        "platelets_eligibility",
    ]


def test_start_requires_the_protocol_and_lab_feed_only(client):
    wf_id = new_workflow(client, {"protocol": ("protocol.pdf", PDF)})
    r = client.post(f"{API}/workflows/{wf_id}/start")
    assert r.status_code == 422 and "lab_feed" in r.json()["detail"]
    # The templates are optional, so they are never listed as missing.
    assert client.get(f"{API}/workflows/{wf_id}").json()["missing_files"] == ["lab_feed"]


def lab_csv_with_keys(*rows: str) -> bytes:
    """A lab feed keyed to the protocol's own field keys (no templates were used)."""
    rename = {
        "alt_hepatotoxicity_stop": "alt_interruption",
        "platelets_eligibility": "platelet_exclusion",
        "crcl_discontinue": "crcl_stop",
    }
    text = lab_csv(*rows).decode()
    for old, new in rename.items():
        text = text.replace(old, new)
    return text.encode()


def test_without_templates_the_protocol_alone_defines_the_fields(client, fake_llm, fake_parser):
    fake_llm.rules = {
        new: fake_llm.rules[old]
        for old, new in [
            ("alt_hepatotoxicity_stop", "alt_interruption"),
            ("platelets_eligibility", "platelet_exclusion"),
            ("crcl_discontinue", "crcl_stop"),
        ]
    }
    wf_id = new_workflow(
        client, files(lab_csv_with_keys("alt", "plt_100", "crcl"), templates=False)
    )
    client.post(f"{API}/workflows/{wf_id}/start")
    run_until_idle()

    spec = client.get(f"{API}/workflows/{wf_id}/field-spec").json()["fields"]
    assert [f["key"] for f in spec] == ["alt_interruption", "platelet_exclusion", "crcl_stop"]
    assert {(f["found_in"], f["source_template"]) for f in spec} == {("protocol", None)}
    assert "DraftSpec" not in fake_llm.calls  # no template to read

    assert client.post(f"{API}/workflows/{wf_id}/field-spec/confirm").status_code == 200
    run_until_idle()
    fields = {
        f["field_key"]: f["status"] for f in client.get(f"{API}/workflows/{wf_id}/fields").json()
    }
    assert fields["alt_interruption"] == "matched"
    assert fields["platelet_exclusion"] == "matched"
    tickets = [t["field_key"] for t in client.get(f"{API}/workflows/{wf_id}/tickets").json()]
    assert tickets == ["crcl_stop"]  # the LLM's misread quote is still caught


def test_a_template_field_the_protocol_lacks_is_added_and_flagged(client, fake_llm, fake_parser):
    # The protocol (as found) has no creatinine clearance rule; the SAP template asks for it.
    fake_llm.discovered = {"fields": fake_llm.discovered["fields"][:2]}
    fake_llm.rules = {k: v for k, v in fake_llm.rules.items() if k != "crcl_discontinue"}
    wf_id = new_workflow(client, files(lab_csv("alt", "plt_100", "crcl")))
    client.post(f"{API}/workflows/{wf_id}/start")
    run_until_idle()
    spec = {f["key"]: f for f in client.get(f"{API}/workflows/{wf_id}/field-spec").json()["fields"]}
    assert spec["crcl_discontinue"]["found_in"] == "template"
    assert spec["crcl_discontinue"]["source_template"] == "sap"

    client.post(f"{API}/workflows/{wf_id}/field-spec/confirm")
    run_until_idle()
    [ticket] = client.get(f"{API}/workflows/{wf_id}/tickets").json()
    assert (ticket["field_key"], ticket["reason"]) == ("crcl_discontinue", "missing_in_protocol")


def test_new_protocol_version_finds_fields_again_and_keeps_confirmed_ones(
    client, fake_llm, fake_parser
):
    wf_id = new_workflow(client, files(lab_csv("alt", "plt_100", "crcl"), templates=False))
    client.post(f"{API}/workflows/{wf_id}/start")
    run_until_idle()
    # The reviewer renames a field to match the lab feed, then confirms.
    spec = client.get(f"{API}/workflows/{wf_id}/field-spec").json()["fields"]
    spec[0] |= {"key": "alt_hepatotoxicity_stop", "label": "ALT (reviewed)"}
    client.put(f"{API}/workflows/{wf_id}/field-spec", json={"fields": spec})
    client.post(f"{API}/workflows/{wf_id}/field-spec/confirm")
    run_until_idle()

    # Amendment: a new protocol PDF is uploaded and Phase 1 re-run.
    client.put(
        f"{API}/workflows/{wf_id}/files/protocol",
        files={"file": ("protocol_v2.pdf", PDF + b" amendment 1")},
    )
    client.post(f"{API}/workflows/{wf_id}/rerun")
    run_until_idle()
    assert state(client, wf_id) == ("field_spec", "needs_review")
    assert fake_parser.calls == 2 and fake_llm.calls.count("DiscoveryAnswer") == 2
    again = client.get(f"{API}/workflows/{wf_id}/field-spec").json()["fields"]
    assert again[0]["key"] == "alt_hepatotoxicity_stop"  # the reviewer's key and label win
    assert again[0]["label"] == "ALT (reviewed)"
    drafted = [
        e
        for e in client.get(f"{API}/workflows/{wf_id}/events").json()
        if e["type"] == "field_spec.drafted"
    ]
    assert drafted[0]["payload"]["carried_over"] == 3  # events are newest first


@pytest.mark.parametrize(
    ("kind", "name", "data", "needle"),
    [
        ("protocol", "p.docx", b"x", "must be a .pdf"),
        ("protocol", "p.pdf", b"not a pdf", "not a PDF"),
        ("crf_template", "crf.docx", b"not a zip", "not a readable .docx"),
        ("lab_feed", "labs.csv", b"field_key,parameter\nalt,ALT\n", "problem"),
    ],
)
def test_uploads_are_validated(client, kind, name, data, needle):
    wf_id = new_workflow(client, {})
    r = client.put(f"{API}/workflows/{wf_id}/files/{kind}", files={"file": (name, data)})
    assert r.status_code == 422 and needle in r.json()["detail"]


def test_lab_feed_upload_lists_every_bad_line(client):
    wf_id = new_workflow(client, {})
    bad = lab_csv("alt").decode() + "platelets_eligibility,Platelets,<,lots,absolute,exclude,,,,,\n"
    r = client.put(
        f"{API}/workflows/{wf_id}/files/lab_feed", files={"file": ("l.csv", bad.encode())}
    )
    assert r.status_code == 422
    assert r.json()["errors"][0].startswith("Line 3: threshold")


def test_llm_account_problem_fails_at_once(client, fake_parser, monkeypatch):
    monkeypatch.setenv("CONCORD_JOB_MAX_ATTEMPTS", "3")
    get_settings.cache_clear()
    set_llm(FakeLLM(error=LLMError("Ollama returned HTTP 402: needs credits", 402)))
    wf_id = new_workflow(client, files(lab_csv("alt")))
    client.post(f"{API}/workflows/{wf_id}/start")
    run_until_idle()
    assert state(client, wf_id) == ("field_spec", "failed")
    assert any("failed" in n["title"] for n in client.get(f"{API}/notifications").json())
    # A failed run can be re-run (e.g. after adding credits).
    assert client.get(f"{API}/workflows/{wf_id}").json()["can_rerun"] is True


def test_lab_feed_template_download(client):
    r = client.get(f"{API}/lab-feed/template.csv")
    assert r.status_code == 200
    assert r.text.splitlines()[0].startswith("field_key,parameter,comparator,threshold")


@pytest.mark.parametrize("path", ["/workflows/999", "/workflows/999/tickets", "/tickets/999"])
def test_unknown_ids_return_404(client, path):
    assert client.get(f"{API}{path}").status_code == 404
