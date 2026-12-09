"""Compare protocol rules with lab-feed rules, field by field. Pure functions, no database.

A field is consistent only when both sources hold the same set of rules and every
part of every rule is the same: parameter, comparator, threshold(s), basis, unit,
timepoint, action and action detail. Numbers are compared as numbers and absolute
thresholds in different but convertible units are converted (10 g/dL == 100 g/L).
No AI is used here, so every decision can be explained and repeated.
"""

import math
import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import pint

from concord.contracts import Rule, ThresholdBasis, TicketReason
from concord.pipeline.extraction import normalize_text, numbers_in

# ---------------------------------------------------------------- units

_ureg = pint.UnitRegistry()
_ureg.define("cell = 1 = cells")  # "cells/uL" is a count per volume
_SCALE = re.compile(r"^(?:x\s*)?10\s*(?:\^|\*\*)\s*(-?\d+)\s*(.*)$", re.IGNORECASE)


def normalize_unit(unit: str | None) -> str:
    """A canonical spelling for comparing unit strings.

    Args:
        unit: e.g. " x10^9 /L", "µmol/L", "IU/L".

    Returns:
        e.g. "10^9/l"-style text: spaces removed, micro sign -> "u", "IU" -> "U",
        "**" -> "^", a leading "x" before a power of ten removed. "" for None.
    """
    if not unit:
        return ""
    u = unit.strip().replace(" ", "").replace("µ", "u").replace("μ", "u").replace("**", "^")
    u = re.sub(r"^[x×]", "", u)
    u = re.sub(r"\bIU\b", "U", u)  # international units and enzyme units are the same for labs
    return u


def to_quantity(value: float, unit: str | None) -> pint.Quantity | None:
    """Turn a number and a unit string into a pint quantity, or None if pint can't read it.

    Handles a power-of-ten prefix that pint cannot parse itself ("10^9/L" means
    10^9 per litre).

    Args:
        value: The number.
        unit: The unit as written.

    Returns:
        A pint Quantity, or None.
    """
    u = normalize_unit(unit)
    if not u:
        return None
    factor = 1.0
    m = _SCALE.match(u)
    if m:
        factor, u = 10.0 ** int(m.group(1)), m.group(2) or "1"
        if u.startswith("/"):
            u = "1" + u
    try:
        return _ureg.Quantity(value * factor, u)
    except Exception:  # pint raises several error types for unknown units
        return None


def same_number(a: float | None, b: float | None) -> bool:
    """Equal numbers, allowing for float rounding (3 == 3.0, 0.1+0.2 == 0.3)."""
    if a is None or b is None:
        return a is b
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def same_amount(a: float | None, a_unit: str | None, b: float | None, b_unit: str | None) -> bool:
    """Do two amounts mean the same quantity? (10 g/dL vs 100 g/L -> True)

    Args:
        a, a_unit: Protocol number and unit.
        b, b_unit: Lab feed number and unit.

    Returns:
        True when the units are spelled the same and the numbers are equal, or when
        both convert to the same quantity. False otherwise (including unreadable units).
    """
    if a is None or b is None:
        return a is b
    if normalize_unit(a_unit) == normalize_unit(b_unit):
        return same_number(a, b)
    qa, qb = to_quantity(a, a_unit), to_quantity(b, b_unit)
    if qa is None or qb is None:
        return False
    try:
        return same_number(qa.to_base_units().magnitude, qb.to_base_units().magnitude) and (
            qa.to_base_units().units == qb.to_base_units().units
        )
    except pint.errors.DimensionalityError:
        return False


def _timepoint(t: str) -> str:
    """Canonical timepoint: "Cycle 1 Day 1" -> "cycle_1_day_1"."""
    return re.sub(r"[\s\-]+", "_", t.strip().lower())


# ---------------------------------------------------------------- comparing rules


class Outcome(StrEnum):
    MATCH = "match"
    RULE_MISMATCH = TicketReason.RULE_MISMATCH.value
    MISSING_IN_PROTOCOL = TicketReason.MISSING_IN_PROTOCOL.value
    MISSING_IN_LAB_FEED = TicketReason.MISSING_IN_LAB_FEED.value
    MISSING_IN_BOTH = TicketReason.MISSING_IN_BOTH.value


@dataclass
class Difference:
    """One way the two sources disagree.

    Attributes:
        pair: Which rule pair (0-based) it is about; None for a whole-field difference.
        part: The rule part ("threshold", "action", ...) or "rule" when a rule exists
            in only one source.
        protocol: The protocol's value, as display text (None when absent).
        lab: The lab feed's value, as display text (None when absent).
    """

    pair: int | None
    part: str
    protocol: str | None
    lab: str | None

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form stored on the ticket."""
        return {"pair": self.pair, "part": self.part, "protocol": self.protocol, "lab": self.lab}


@dataclass
class FieldComparison:
    """The result of comparing one field.

    Attributes:
        field_key: The field.
        outcome: MATCH, or the ticket reason.
        pairs: (protocol index, lab index) pairs, either side None when unpaired.
        differences: Everything that differs (empty on MATCH).
    """

    field_key: str
    outcome: Outcome
    pairs: list[tuple[int | None, int | None]] = field(default_factory=list)
    differences: list[Difference] = field(default_factory=list)


def describe(rule: Rule) -> str:
    """A rule as one line of text, e.g. "ALT > 3 xULN (any) -> interrupt_dosing"."""
    hi = f"-{rule.threshold_high:g}" if rule.threshold_high is not None else ""
    amount = (
        f"{rule.threshold:g}{hi} {rule.unit or ''}".strip()
        if rule.threshold_basis == ThresholdBasis.ABSOLUTE
        else f"{rule.threshold:g}{hi} {rule.threshold_basis.value}"
    )
    detail = f" ({rule.action_detail})" if rule.action_detail else ""
    return (
        f"{rule.parameter} {rule.comparator.value} {amount} [{rule.timepoint}] "
        f"-> {rule.action.value}{detail}"
    )


def _amount_text(rule: Rule) -> str:
    """Threshold for display: "3 xULN", "100 10^9/L", "2-5 mg/dL"."""
    hi = f"-{rule.threshold_high:g}" if rule.threshold_high is not None else ""
    if rule.threshold_basis == ThresholdBasis.ABSOLUTE:
        suffix = rule.unit or ""
    else:
        suffix = rule.threshold_basis.value
    return f"{rule.threshold:g}{hi} {suffix}".strip()


def compare_rules(p: Rule, lab: Rule) -> list[tuple[str, str | None, str | None]]:
    """Compare two rules part by part.

    Args:
        p: The protocol rule.
        lab: The lab feed rule.

    Returns:
        (part, protocol text, lab text) for every part that differs; empty when equal.
    """
    diffs: list[tuple[str, str | None, str | None]] = []

    # Parameter: LOINC codes decide when both have one, otherwise the names.
    if p.loinc_code and lab.loinc_code:
        if p.loinc_code.strip() != lab.loinc_code.strip():
            diffs.append(("loinc_code", p.loinc_code, lab.loinc_code))
    elif normalize_text(p.parameter) != normalize_text(lab.parameter):
        diffs.append(("parameter", p.parameter, lab.parameter))

    if p.comparator != lab.comparator:
        diffs.append(("comparator", p.comparator.value, lab.comparator.value))
    if p.threshold_basis != lab.threshold_basis:
        diffs.append(("threshold_basis", p.threshold_basis.value, lab.threshold_basis.value))
    else:
        # Same basis: compare the amount. Absolute amounts may need unit conversion;
        # relative ones (xULN ...) are plain multipliers.
        if p.threshold_basis == ThresholdBasis.ABSOLUTE:
            same = same_amount(p.threshold, p.unit, lab.threshold, lab.unit) and same_amount(
                p.threshold_high, p.unit, lab.threshold_high, lab.unit
            )
        else:
            same = same_number(p.threshold, lab.threshold) and same_number(
                p.threshold_high, lab.threshold_high
            )
        if not same:
            diffs.append(("threshold", _amount_text(p), _amount_text(lab)))

    if _timepoint(p.timepoint) != _timepoint(lab.timepoint):
        diffs.append(("timepoint", p.timepoint, lab.timepoint))
    if p.action != lab.action:
        diffs.append(("action", p.action.value, lab.action.value))
    # Action details are free text written by different people, so the wording is not
    # compared; the numbers in them are ("for > 2 weeks", "when ALC > 500 cells/uL").
    if numbers_in(normalize_text(p.action_detail)) != numbers_in(normalize_text(lab.action_detail)):
        diffs.append(("action_detail", p.action_detail or None, lab.action_detail or None))
    return diffs


def pair_rules(protocol: list[Rule], lab: list[Rule]) -> list[tuple[int | None, int | None]]:
    """Pair each protocol rule with the lab rule it is most likely meant to equal.

    Greedy: repeatedly take the closest remaining pair (fewest differing parts);
    whatever is left over is unpaired. Fields rarely have more than a few rules.

    Args:
        protocol: The field's protocol rules.
        lab: The field's lab feed rules.

    Returns:
        Pairs of indexes, protocol order first, then unpaired lab rules.
    """
    candidates = sorted(
        (len(compare_rules(p, lr)), i, j)
        for i, p in enumerate(protocol)
        for j, lr in enumerate(lab)
    )
    used_p: set[int] = set()
    used_l: set[int] = set()
    matched: dict[int, int] = {}
    for _, i, j in candidates:
        if i not in used_p and j not in used_l:
            matched[i] = j
            used_p.add(i)
            used_l.add(j)
    pairs: list[tuple[int | None, int | None]] = [(i, matched.get(i)) for i in range(len(protocol))]
    pairs += [(None, j) for j in range(len(lab)) if j not in used_l]
    return pairs


def compare_field(field_key: str, protocol: list[Rule], lab: list[Rule]) -> FieldComparison:
    """Decide whether a field is consistent, and if not, exactly how.

    Args:
        field_key: The field.
        protocol: Its verified protocol rules.
        lab: Its lab feed rules.

    Returns:
        A FieldComparison: MATCH, or a ticket reason with the differences.
    """
    if not protocol and not lab:
        return FieldComparison(field_key, Outcome.MISSING_IN_BOTH)
    if not protocol:
        diffs = [Difference(None, "rule", None, describe(r)) for r in lab]
        return FieldComparison(field_key, Outcome.MISSING_IN_PROTOCOL, [], diffs)
    if not lab:
        diffs = [Difference(None, "rule", describe(r), None) for r in protocol]
        return FieldComparison(field_key, Outcome.MISSING_IN_LAB_FEED, [], diffs)

    pairs = pair_rules(protocol, lab)
    diffs: list[Difference] = []
    for n, (i, j) in enumerate(pairs):
        if i is None:
            diffs.append(Difference(n, "rule", None, describe(lab[j])))  # type: ignore[index]
        elif j is None:
            diffs.append(Difference(n, "rule", describe(protocol[i]), None))
        else:
            diffs += [
                Difference(n, part, a, b) for part, a, b in compare_rules(protocol[i], lab[j])
            ]
    outcome = Outcome.MATCH if not diffs else Outcome.RULE_MISMATCH
    return FieldComparison(field_key, outcome, pairs, diffs)
