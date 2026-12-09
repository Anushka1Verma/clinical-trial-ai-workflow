import pytest

from concord.contracts import Rule
from concord.pipeline.consistency import (
    Outcome,
    compare_field,
    compare_rules,
    normalize_unit,
    same_amount,
)


def rule(**overrides) -> Rule:
    base = {
        "parameter": "ALT",
        "comparator": ">",
        "threshold": 3,
        "threshold_basis": "xULN",
        "timepoint": "any",
        "action": "interrupt_dosing",
        "action_detail": "",
    }
    return Rule.model_validate(base | overrides)


def test_identical_rules_match():
    assert compare_field("alt", [rule()], [rule(threshold=3.0)]).outcome == Outcome.MATCH


def test_each_differing_part_is_named():
    diffs = compare_rules(
        rule(), rule(threshold=2.5, comparator=">=", action="discontinue", timepoint="screening")
    )
    assert [d[0] for d in diffs] == ["comparator", "threshold", "timepoint", "action"]
    assert ("threshold", "3 xULN", "2.5 xULN") in diffs


def test_text_parts_are_normalized():
    p = rule(
        parameter="alt", action_detail="Resume when ALT ≤ 1.5 × ULN", timepoint="Cycle 1 Day 1"
    )
    lab = rule(
        parameter="ALT", action_detail="resume when alt <= 1.5 x uln", timepoint="cycle_1_day_1"
    )
    assert compare_rules(p, lab) == []


def test_loinc_codes_decide_parameter_when_both_present():
    assert (
        compare_rules(rule(parameter="SGPT", loinc_code="1742-6"), rule(loinc_code="1742-6")) == []
    )
    assert compare_rules(rule(loinc_code="1742-6"), rule(loinc_code="1920-8"))[0][0] == "loinc_code"


@pytest.mark.parametrize(
    ("a", "ua", "b", "ub", "same"),
    [
        (10, "g/dL", 100, "g/L", True),
        (100, "10^9/L", 100, "x10^9/L", True),
        (100, "10^9/L", 100000, "10^6/L", True),
        (30, "mL/min", 0.5, "mL/s", True),
        (40, "U/L", 40, "IU/L", True),
        (10, "g/dL", 10, "g/L", False),
        (1, "mg/dL", 1, "mmol/L", False),  # needs molar mass: never assumed
        (5, "furlongs/fortnight-ish", 5, "g/L", False),  # unreadable unit
    ],
)
def test_absolute_amounts_compare_across_units(a, ua, b, ub, same):
    assert same_amount(a, ua, b, ub) is same


def test_basis_mismatch_is_reported_instead_of_threshold():
    diffs = compare_rules(rule(), rule(threshold_basis="absolute", unit="U/L", threshold=120))
    assert [d[0] for d in diffs] == ["threshold_basis"]


def test_rules_are_paired_regardless_of_order():
    p = [rule(), rule(threshold=5, action="discontinue")]
    lab = [rule(threshold=5, action="discontinue"), rule()]
    assert compare_field("alt", p, lab).outcome == Outcome.MATCH


def test_extra_rule_in_one_source_is_a_mismatch():
    result = compare_field("alt", [rule(), rule(threshold=5, action="discontinue")], [rule()])
    assert result.outcome == Outcome.RULE_MISMATCH
    assert [(d.part, d.lab) for d in result.differences] == [("rule", None)]


@pytest.mark.parametrize(
    ("protocol", "lab", "outcome"),
    [
        ([], [], Outcome.MISSING_IN_BOTH),
        ([], [rule()], Outcome.MISSING_IN_PROTOCOL),
        ([rule()], [], Outcome.MISSING_IN_LAB_FEED),
    ],
)
def test_missing_rules(protocol, lab, outcome):
    assert compare_field("alt", protocol, lab).outcome == outcome


def test_rule_validation():
    with pytest.raises(ValueError, match="threshold_high is required"):
        rule(comparator="between")
    with pytest.raises(ValueError, match="only used"):
        rule(threshold_high=5)
    assert rule(comparator="between", threshold=1, threshold_high=2).threshold_high == 2


def test_normalize_unit():
    assert normalize_unit(" x 10^9 / L") == "10^9/L"
    assert normalize_unit("µmol/L") == "umol/L"
    assert normalize_unit(None) == ""


def test_action_detail_compares_numbers_not_wording():
    a = rule(action_detail="re-initiate only when ALC > 500 cells/uL")
    b = rule(action_detail="Re-initiation can only be considered when ALC > 500 cells/µL")
    assert compare_rules(a, b) == []
    parts = [
        d[0] for d in compare_rules(rule(action_detail=""), rule(action_detail="for > 2 weeks"))
    ]
    assert parts == ["action_detail"]
