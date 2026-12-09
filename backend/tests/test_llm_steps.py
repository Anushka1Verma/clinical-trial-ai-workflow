"""The LLM-driven steps (with a fake LLM) and the Ollama client (with a fake transport)."""

from types import SimpleNamespace

import pytest
from fakes import PASSAGES, FakeLLM
from ollama import ResponseError
from pydantic import BaseModel, SecretStr

from concord.config import Settings
from concord.contracts import FieldSpec, TemplateSource
from concord.llm import LLMError, OllamaLLM, extract_json
from concord.pipeline.extraction import (
    RuleDraft,
    extract_field,
    quote_in_passage,
    threshold_in_quote,
    verify,
)
from concord.pipeline.field_spec import DraftField, _merge, slugify
from concord.pipeline.protocol import merge_chunks
from concord.pipeline.search import PassageIndex
from concord.pipeline.templates import TemplateItem

# ---------------------------------------------------------------- field spec


def item(i, source=TemplateSource.CRF):
    return TemplateItem(i, source, f"Table 1, row {i}", "Labs", f"item {i}")


def test_merge_drops_invented_fields_and_combines_duplicates():
    items = {1: item(1), 2: item(2, TemplateSource.SAP)}
    drafts = [
        DraftField(key="ALT rule", label="ALT", item_ids=[1], search_terms=["alt"]),
        DraftField(key="alt_rule", label="ALT again", item_ids=[2], search_terms=["uln"]),
        DraftField(key="ghost", label="Ghost", item_ids=[42]),
    ]
    [spec] = _merge(drafts, items)
    assert spec.key == "alt_rule"
    assert spec.source_template == TemplateSource.BOTH
    assert spec.search_terms == ["alt", "uln"]
    assert spec.template_location == "CRF > Labs > Table 1, row 1; SAP > Labs > Table 1, row 2"


@pytest.mark.parametrize(
    ("text", "slug"), [("ALT > 3x ULN", "alt_3x_uln"), ("3 rule", "field_3_rule"), ("x", "x_field")]
)
def test_slugify(text, slug):
    assert slugify(text) == slug


# ---------------------------------------------------------------- extraction checks


def test_quote_matching():
    passage = "Study drug must be interrupted if ALT > 3 × ULN at any visit."
    assert quote_in_passage("ALT > 3 x ULN at any visit", passage)  # symbols normalized
    assert quote_in_passage(
        "Study drug must be inter- rupted if ALT > 3 × ULN", passage
    )  # artefact
    assert not quote_in_passage("Study drug must be interrupted if ALT > 5 × ULN", passage)
    assert not quote_in_passage("ALT > 5", passage)  # short quotes must be exact


def test_threshold_must_be_in_quote():
    draft = RuleDraft.model_validate(
        {
            "parameter": "ALT",
            "comparator": ">",
            "threshold": 5,
            "threshold_basis": "xULN",
            "action": "discontinue",
            "passage_id": 1,
            "quote": "Study drug must be interrupted if ALT > 3 × ULN at any visit.",
        }
    )
    assert not threshold_in_quote(draft, draft.quote)
    [found] = verify(draft, "alt", {1: PASSAGES[0]})
    assert (found.verified, found.note) == (False, "Threshold number is not in the quote.")
    assert verify(draft, "alt", {})[0].note == "Cites a passage it was not shown."


def test_extract_field_end_to_end_with_fake_llm():
    spec = FieldSpec(
        key="alt_hepatotoxicity_stop", label="ALT rule", parameter="ALT", loinc_code="1742-6"
    )
    [found] = extract_field(spec, PassageIndex(PASSAGES), FakeLLM())
    assert found.verified
    assert found.rule.loinc_code == "1742-6"  # filled in from the spec
    assert found.evidence["page"] == 45 and found.evidence["section"].endswith("Hepatic toxicity")


def test_search_ranks_the_relevant_passage_first():
    index = PassageIndex(PASSAGES)
    assert index.search("platelet count exclusion", k=1)[0].id == 2
    assert index.search("creatinine clearance renal", k=1)[0].id == 3
    assert PassageIndex([]).search("anything") == []


def test_merge_chunks_joins_same_section_and_splits_long_text():
    chunks = [("a" * 50, "S1", [1]), ("b" * 50, "S1", [2]), ("c" * 50, "S2", [2])]
    passages = merge_chunks(chunks, max_chars=1000)
    assert [(p.section, p.pages) for p in passages] == [("S1", [1, 2]), ("S2", [2])]
    long = merge_chunks([("Sentence. " * 300, "S", [1])], max_chars=500)
    assert len(long) > 1 and all(len(p.text) <= 750 for p in long)


# ---------------------------------------------------------------- Ollama client


class Answer(BaseModel):
    reply: str


class FakeOllamaClient:
    """Stands in for ollama.Client: returns queued replies and records requests."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def chat(self, **kwargs):
        self.requests.append(kwargs)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(message=SimpleNamespace(content=reply))


def settings(**kw) -> Settings:
    # _env_file=None: never read the developer's .env (and its real key) in tests.
    return Settings(_env_file=None, llm_model="test-model", llm_api_key=None, **kw)


def test_parses_fenced_json_and_sends_schema_in_prompt():
    fake = FakeOllamaClient('Sure!\n```json\n{"reply": "hello"}\n```')
    assert OllamaLLM(settings(), client=fake).chat_json("sys", "hi", Answer).reply == "hello"
    req = fake.requests[0]
    assert req["model"] == "test-model" and req["format"] is None  # cloud: no `format`
    assert '"reply"' in req["messages"][0]["content"]  # schema is in the system prompt
    assert req["options"] == {"temperature": 0}


def test_enforce_schema_sends_format():
    fake = FakeOllamaClient('{"reply": "x"}')
    OllamaLLM(settings(llm_enforce_schema=True), client=fake).chat_json("s", "u", Answer)
    assert fake.requests[0]["format"]["properties"]["reply"]["type"] == "string"


def test_invalid_reply_is_retried_with_the_error():
    fake = FakeOllamaClient('{"wrong": 1}', '{"reply": "fixed"}')
    assert OllamaLLM(settings(), client=fake).chat_json("s", "u", Answer).reply == "fixed"
    assert "not valid for the schema" in fake.requests[1]["messages"][-1]["content"]


def test_gives_up_after_retries():
    fake = FakeOllamaClient("nope", "nope", "nope")
    with pytest.raises(LLMError, match="No valid Answer"):
        OllamaLLM(settings(llm_max_retries=2), client=fake).chat_json("s", "u", Answer)


@pytest.mark.parametrize(
    ("status", "hint"), [(402, "credits"), (401, "OLLAMA_API_KEY"), (404, "model")]
)
def test_http_errors_explain_themselves(status, hint):
    fake = FakeOllamaClient(ResponseError("boom", status))
    with pytest.raises(LLMError, match=hint) as exc:
        OllamaLLM(settings(), client=fake).chat_json("s", "u", Answer)
    assert exc.value.status_code == status


def test_api_key_goes_in_the_bearer_header_and_not_in_repr():
    s = Settings(
        _env_file=None, llm_base_url="https://ollama.com", llm_api_key=SecretStr("secret-123")
    )
    header = OllamaLLM(s).client._client.headers.get("authorization", "")
    assert header == "Bearer secret-123", "the bearer header does not carry the configured key"
    assert "secret-123" not in repr(s)


def test_extract_json():
    assert extract_json('noise {"a": {"b": 1}} trailing') == '{"a": {"b": 1}}'
    assert extract_json("no json") == "no json"


def test_summary_of_changes_is_not_searched():
    from concord.pipeline.protocol import Passage
    from concord.pipeline.search import searchable

    passages = [
        Passage(1, "ALT <= 2.0 x ULN", "4.1 Inclusion Criteria", [31]),
        Passage(2, "Prior version allowed ALT <= 3.0 x ULN", "Summary of Changes", [110]),
    ]
    assert [p.id for p in searchable(passages, ["summary of changes"])] == [1]


def test_ai_copies_code_converts():
    """Inclusion criteria are flipped, units read from the quote, pairs split, repeats merged."""
    from concord.pipeline.extraction import RuleDraft, dedupe, verify
    from concord.pipeline.protocol import Passage

    text = (
        "9. Adequate hematological function defined by platelet count ≥ 100 × 10 9 /L\n"
        "- ALT or AST > 8 × ULN"
    )
    shown = {
        7: Passage(7, text, "4.1 Inclusion Criteria", [31]),
        8: Passage(8, text, "Synopsis > Other general inclusion criteria:", [5]),
    }

    def draft(pid, **kw):
        return RuleDraft.model_validate({"passage_id": pid, **kw})

    platelets = dict(
        parameter="platelet count",
        comparator=">=",
        threshold=100,
        threshold_basis="xULN",
        action="exclude",
        criterion="inclusion",
        quote="platelet count ≥ 100 × 10 9 /L",
    )
    found = verify(draft(7, **platelets), "plt", shown) + verify(
        draft(8, **platelets), "plt", shown
    )
    found = dedupe(found)
    assert len(found) == 1
    rule = found[0].rule
    assert (rule.comparator.value, rule.threshold_basis.value, rule.unit, rule.timepoint) == (
        "<",
        "absolute",
        "10^9/L",
        "screening",
    )
    assert found[0].evidence["also_on_pages"] == [5]
    assert any("inclusion criterion" in c for c in found[0].evidence["normalized"])

    liver = verify(
        draft(
            7,
            parameter="ALT",
            comparator=">",
            threshold=8,
            threshold_basis="xULN",
            action="discontinue",
            quote="ALT or AST > 8 × ULN",
        ),
        "liver",
        shown,
    )
    assert [f.rule.parameter for f in liver] == ["ALT", "AST"]


def test_quote_in_neighbouring_passage_is_accepted():
    from concord.pipeline.extraction import RuleDraft, verify
    from concord.pipeline.protocol import Passage

    shown = {
        1: Passage(1, "Lymphocyte counts are monitored.", "9.8.4", [55]),
        2: Passage(
            2,
            "If the ALC is confirmed below the 200 cells/µL limit, "
            "study treatment should be interrupted.",
            "9.8.4",
            [55],
        ),
    }
    [f] = verify(
        RuleDraft.model_validate(
            {
                "passage_id": 1,
                "parameter": "ALC",
                "comparator": "<",
                "threshold": 200,
                "threshold_basis": "absolute",
                "action": "interrupt_dosing",
                "quote": "If the ALC is confirmed below the 200 cells/µL limit",
            }
        ),
        "alc",
        shown,
    )
    assert f.verified and f.evidence["passage_id"] == 2 and f.evidence["cited_passage_id"] == 1
    assert f.rule.unit == "cells/µL"


def test_rule_for_another_test_or_timepoint_does_not_fit():
    from concord.contracts import FieldSpec, Rule
    from concord.pipeline.normalize import field_mismatch

    anc = FieldSpec(
        key="anc_on_treatment",
        label="ANC during treatment",
        parameter="Absolute neutrophil count",
        search_terms=["ANC"],
        timepoint="any",
    )
    alc = Rule(
        parameter="Absolute lymphocyte count",
        comparator="<",
        threshold=200,
        threshold_basis="absolute",
        unit="cells/uL",
        action="interrupt_dosing",
    )
    assert field_mismatch(alc, anc).startswith("Different test")
    assert field_mismatch(alc.model_copy(update={"parameter": "ANC"}), anc) == ""
    screening = anc.model_copy(update={"timepoint": "screening"})
    assert field_mismatch(alc.model_copy(update={"parameter": "ANC"}), screening).startswith(
        "Different timepoint"
    )


# ---------------------------------------------------------------- protocol defines the fields


def test_discovery_reads_candidates_merges_repeats_and_trusts_headings():
    from concord.pipeline.discovery import DiscoveryAnswer, discover_fields, is_candidate
    from concord.pipeline.protocol import Passage

    synopsis = Passage(1, "Platelet count >= 100 x 10^9/L.", "Synopsis > Inclusion Criteria", [5])
    body = Passage(2, "Platelet count >= 100 x 10^9/L.", "4.1 Inclusion Criteria", [31])
    alc = Passage(3, "If ALC < 200 cells/uL, interrupt treatment.", "6.3 Lymphocytes", [40])
    prose = Passage(4, "Subjects attend 12 visits over 52 weeks.", "3 Study design", [20])
    assert [is_candidate(p) for p in (synopsis, body, alc, prose)] == [True, True, True, False]

    class LLM:
        calls = 0

        def chat_json(self, system, user, schema):
            LLM.calls += 1
            assert "[passage 4]" not in user  # not a candidate: never sent
            return DiscoveryAnswer.model_validate(
                {
                    "fields": [
                        # Found twice (synopsis and body) under different keys: one field.
                        {
                            "key": "plt_incl",
                            "label": "Platelets",
                            "parameter": "Platelet count",
                            "timepoint": "any",
                            "search_terms": ["platelet"],
                            "passage_ids": [1],
                        },
                        {
                            "key": "platelet_min",
                            "label": "Platelet minimum",
                            "parameter": "Platelets",
                            "timepoint": "screening",
                            "search_terms": ["inclusion"],
                            "passage_ids": [2],
                        },
                        {
                            "key": "alc_interrupt",
                            "label": "ALC interruption",
                            "parameter": "ALC",
                            "timepoint": "any",
                            "passage_ids": [3],
                        },
                        {
                            "key": "invented",
                            "label": "Lipase",
                            "parameter": "Lipase",
                            "passage_ids": [77],
                        },
                    ]
                }
            )

    specs = discover_fields([synopsis, body, alc, prose], LLM())
    assert LLM.calls == 1
    assert [s.key for s in specs] == ["plt_incl", "alc_interrupt"]
    plt = specs[0]
    assert plt.timepoint == "screening"  # the Inclusion heading decides, not the LLM's "any"
    assert (
        plt.protocol_location
        == "p. 5 (Synopsis > Inclusion Criteria); p. 31 (4.1 Inclusion Criteria)"
    )
    assert plt.search_terms == ["platelet", "inclusion"]
    assert plt.found_in == "protocol" and plt.source_template is None


def spec(key, parameter, timepoint="", **kw):
    return FieldSpec(key=key, label=parameter, parameter=parameter, timepoint=timepoint, **kw)


def test_templates_check_and_extend_the_protocol_fields():
    from concord.pipeline.field_spec import combine

    protocol = [
        spec("platelet_exclusion", "Platelet count", "screening", protocol_location="p. 31"),
        spec("alt_stop", "ALT", "any"),
        spec("anc_screening", "ANC", "screening"),
    ]
    templates = [
        spec(
            "platelets_eligibility",
            "Platelets",
            found_in="template",
            source_template=TemplateSource.CRF,
            template_location="CRF > Labs > row 2",
        ),
        spec(
            "anc_on_treatment",
            "ANC",
            "any",
            found_in="template",
            source_template=TemplateSource.SAP,
        ),  # a different timepoint: a different field
        spec(
            "hba1c_eligibility",
            "HbA1c",
            "screening",
            found_in="template",
            source_template=TemplateSource.SAP,
        ),
    ]
    specs, carried = combine(protocol, templates)
    by_key = {s.key: s for s in specs}
    assert list(by_key) == [
        "platelets_eligibility",  # protocol field, template's key
        "alt_stop",
        "anc_screening",
        "anc_on_treatment",
        "hba1c_eligibility",
    ]
    assert by_key["platelets_eligibility"].found_in == "both"
    assert by_key["platelets_eligibility"].protocol_location == "p. 31"
    assert by_key["platelets_eligibility"].template_location == "CRF > Labs > row 2"
    assert by_key["alt_stop"].found_in == "protocol"  # no template asks: still a field
    assert by_key["anc_on_treatment"].found_in == "template"
    assert by_key["hba1c_eligibility"].found_in == "template"  # guard: kept, will be flagged
    assert carried == 0

    # No templates at all: the protocol's fields, unchanged.
    assert combine(protocol)[0] == protocol


def test_rerun_carries_over_confirmed_fields():
    from concord.pipeline.field_spec import combine

    previous = [
        spec("plt_reviewed", "Platelets", "screening", description="Reviewed wording."),
        spec("crcl_stop", "Creatinine clearance", "any"),
    ]
    new_protocol = [spec("platelet_min", "Platelet count", "screening"), spec("ast", "AST", "any")]
    specs, carried = combine(new_protocol, None, previous)
    assert carried == 1
    assert [s.key for s in specs] == ["plt_reviewed", "ast", "crcl_stop"]
    assert specs[0].description == "Reviewed wording."
    assert specs[2].protocol_location == "Not found in this protocol version."


def test_discovery_drops_non_lab_tests_and_merges_name_variants():
    from concord.pipeline.discovery import DiscoveryAnswer, discover_fields
    from concord.pipeline.protocol import Passage

    p = Passage(1, "eGFR >= 30 mL/min; heart rate < 50 bpm; FEV1 < 70%.", "Exclusions", [33])

    class LLM:
        def chat_json(self, system, user, schema):
            return DiscoveryAnswer.model_validate(
                {
                    "fields": [
                        {
                            "key": "egfr",
                            "label": "eGFR",
                            "parameter": "Estimated glomerular filtration rate",
                            "passage_ids": [1],
                        },
                        {
                            "key": "egfr_2",
                            "label": "eGFR",
                            "parameter": "Estimated glomerular filtration rate (eGFR)",
                            "passage_ids": [1],
                        },
                        {
                            "key": "hr",
                            "label": "Heart rate",
                            "parameter": "Heart rate",
                            "passage_ids": [1],
                        },
                        {"key": "fev1", "label": "FEV1", "parameter": "FEV1", "passage_ids": [1]},
                    ]
                }
            )

    assert [s.key for s in discover_fields([p], LLM())] == ["egfr"]


def test_crf_and_sap_rows_for_one_rule_join_one_field():
    from concord.pipeline.field_spec import combine

    protocol = [spec("alt_stop", "ALT/AST", "any")]
    templates = [
        spec(
            "alt_crf",
            "ALT",
            "any",
            found_in="template",
            source_template=TemplateSource.CRF,
            template_location="CRF > 5.1",
        ),
        spec(
            "alt_sap",
            "ALT",
            "any",
            found_in="template",
            source_template=TemplateSource.SAP,
            template_location="SAP > 9.4",
        ),
    ]
    [field], _ = combine(protocol, templates)
    assert (field.key, field.found_in, field.source_template) == ("alt_crf", "both", "both")
    assert field.template_location == "CRF > 5.1; SAP > 9.4"


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Hemoglobin A1c", "HbA1c", True),
        ("Absolute neutrophil count (ANC)", "ANC", True),
        ("Platelets", "Platelet count", True),
        ("Hemoglobin", "HbA1c", False),
        ("Absolute lymphocyte count", "ANC", False),
        ("Absolute lymphocyte count", "ALC", True),
    ],
)
def test_lab_test_names_compare_loosely(a, b, same):
    from concord.pipeline.normalize import lab_test_words

    assert (lab_test_words(a) == lab_test_words(b)) is same
