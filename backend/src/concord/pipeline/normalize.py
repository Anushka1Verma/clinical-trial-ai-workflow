"""Turn a rule as the AI copied it into the canonical form both sources are compared in.

The AI is asked to COPY: the comparator as written, the threshold number, and whether
the sentence is an inclusion criterion, an exclusion criterion or neither. Code then
does the CONVERSIONS, because a small model does them unreliably and code does them
the same way every time:

    - an inclusion criterion is turned into the condition that excludes:
      "platelet count >= 100" -> "< 100", action exclude, timepoint screening;
    - the unit and basis are read from the quote, right after the threshold:
      "1.5 x 10 9 /L" -> 10^9/L absolute, "2.0 x ULN" -> xULN, "8 g/dL" -> g/dL;
    - "ALT or AST > 8 x ULN" becomes two rules, one per parameter;
    - the same rule found twice (the synopsis repeats the eligibility criteria) is
      kept once, with every page it was seen on.

Every change is recorded in the rule's evidence ("normalized"), so a reviewer can see
what code did to what the AI returned.
"""

import re
from typing import Any

from concord.contracts import Comparator, FieldSpec, Rule, RuleAction, ThresholdBasis

# Reversing a comparison: the excluding condition of "x >= 100" is "x < 100".
_INVERSE = {
    Comparator.GE: Comparator.LT,
    Comparator.GT: Comparator.LE,
    Comparator.LE: Comparator.GT,
    Comparator.LT: Comparator.GE,
}

_NUMBER = re.compile(r"\d+(?:\.\d+)?")

# What may follow the threshold number in the quote. Checked in this order.
_RELATIVE = [
    (
        re.compile(r"^\s*[x×]\s*(?:the\s+)?(?:ULN\b|upper\s+limit\s+of\s+normal)", re.I),
        ThresholdBasis.X_ULN,
    ),
    (
        re.compile(r"^\s*[x×]\s*(?:the\s+)?(?:LLN\b|lower\s+limit\s+of\s+normal)", re.I),
        ThresholdBasis.X_LLN,
    ),
    (re.compile(r"^\s*[x×]\s*(?:the\s+)?baseline", re.I), ThresholdBasis.X_BASELINE),
]
# "x 10 9 /L", "× 109/L", "x10^9/L" (PDF text loses the superscript).
_POWER_UNIT = re.compile(r"^\s*[x×]\s*10\s*\^?\s*(\d{1,2})\s*/\s*([A-Za-zµμ]+)")
# A unit with a slash ("cells/µL", "g/dL", "mL/min/1.73 m 2") or a few bare ones.
_SLASH_UNIT = re.compile(r"^\s*([A-Za-zµμ]+/[A-Za-zµμ]+(?:\s*/\s*1\.73\s*m\s*2)?)")
_BARE_UNIT = re.compile(r"^\s*(%|ms\b|bpm\b|mm\s*Hg\b)")

# "ALT or AST > 8", "(AST) and alanine aminotransferase (ALT) levels <= 2.0".
_PAIR = re.compile(
    r"\(?\b([A-Z][A-Za-z0-9]{1,5})\)?\s+(?:or|and)\s+(?:[a-z][a-z ]*\()?([A-Z][A-Za-z0-9]{1,5})"
    r"\)?\s+(?:levels?\s+|values?\s+)?(?:[<>≤≥=]|is\s+|are\s+)"
)


def criterion_from_section(section: str, ai_says: str) -> str:
    """Decide whether a rule is an inclusion criterion, an exclusion criterion or neither.

    The protocol's own heading decides ("4.1 Inclusion Criteria", "Exclusions related
    to general health", "5.1 Discontinuation from Study Treatment"); a small model
    mislabels these. The AI's answer is used only when the passage has no heading.

    Args:
        section: The passage's heading path.
        ai_says: What the AI returned ("inclusion", "exclusion" or "other").

    Returns:
        "inclusion", "exclusion" or "other".
    """
    s = section.lower()
    if "inclusion" in s:
        return "inclusion"
    if "exclusion" in s:
        return "exclusion"
    return "other" if s.strip() else ai_says


_WORD = re.compile(r"[a-z0-9]+")
_GENERIC = {"count", "level", "levels", "value", "values", "serum", "blood", "plasma", "total"}


# Full lab test names -> their standard abbreviation, so both spellings compare equal.
_ABBREVIATIONS = [
    (
        re.compile(r"h(?:a)?emoglobin a1c|glycated h(?:a)?emoglobin|glycosylated h(?:a)?emoglobin"),
        "hba1c",
    ),
    (re.compile(r"absolute neutrophil(?: count)?"), "anc"),
    (re.compile(r"absolute lymphocyte(?: count)?"), "alc"),
    (re.compile(r"white blood cell(?: count)?|leukocyte(?: count)?"), "wbc"),
    (re.compile(r"estimated glomerular filtration rate"), "egfr"),
    (re.compile(r"alanine aminotransferase"), "alt"),
    (re.compile(r"aspartate aminotransferase"), "ast"),
    (re.compile(r"creatinine clearance"), "crcl"),
    (re.compile(r"haemoglobin"), "hemoglobin"),
    # Keep the cell type next to its count abbreviation, so "Lymphocytes" still
    # matches "ALC" and "Neutrophils" matches "ANC".
    (re.compile(r"\banc\b"), "anc neutrophil"),
    (re.compile(r"\balc\b"), "alc lymphocyte"),
]


def lab_test_words(text: str) -> set[str]:
    """The words that name a lab test, compared loosely.

    Lowercase, standard abbreviations used ("Hemoglobin A1c" -> "hba1c", "absolute
    neutrophil count" -> "anc"), plural "s" removed, and generic words dropped, so
    "Platelets", "Platelet count" and "platelet" all give {"platelet"}, and
    "ANC" and "absolute neutrophil count" both give {"anc", "neutrophil"}.
    """
    text = text.lower()
    for pattern, abbreviation in _ABBREVIATIONS:
        text = pattern.sub(abbreviation, text)
    words = set()
    for w in _WORD.findall(text):
        if len(w) > 3 and w.endswith("s"):
            w = w[:-1]
        if w not in _GENERIC:
            words.add(w)
    return words


def field_mismatch(rule: Rule, spec: FieldSpec) -> str:
    """Why a rule does not belong to the field it was extracted for ("" when it fits).

    Two checks:
      - the rule's lab test must be named by the field: every word of the rule's
        parameter appears in the field's key, label, parameter or search terms,
        compared with lab_test_words ("Platelets" fits a "Platelet count" field;
        "Absolute lymphocyte count" does not fit an ANC field);
      - when the field has a timepoint, the rule's timepoint must be the same
        (an on-treatment ALC rule does not fit a screening field).

    Args:
        rule: The rule after normalization.
        spec: The field it was extracted for.

    Returns:
        A note for the reviewer, or "".
    """
    field_words = lab_test_words(
        " ".join([spec.key.replace("_", " "), spec.label, spec.parameter, *spec.search_terms])
    )
    rule_words = lab_test_words(rule.parameter)
    if rule_words and not rule_words <= field_words:
        return f"Different test: '{rule.parameter}' is not the field's '{spec.parameter}'."
    want = spec.timepoint.strip().lower().replace(" ", "_")
    have = rule.timepoint.strip().lower().replace(" ", "_")
    if want and have != want:
        return f"Different timepoint: the rule applies at '{have}', the field at '{want}'."
    return ""


def read_amount(quote: str, threshold: float) -> tuple[ThresholdBasis, str | None] | None:
    """Read the basis and unit written right after the threshold in the quote.

    Args:
        quote: The exact protocol text the rule came from.
        threshold: The rule's threshold number.

    Returns:
        (basis, unit) when the text after the first occurrence of the number says
        what it is ("x ULN" -> (xULN, None); "x 10 9 /L" -> (absolute, "10^9/L");
        "g/dL" -> (absolute, "g/dL")); None when nothing recognisable follows.
    """
    for m in _NUMBER.finditer(quote):
        if abs(float(m.group()) - threshold) > 1e-9:
            continue
        after = quote[m.end() :]
        for pattern, basis in _RELATIVE:
            if pattern.match(after):
                return basis, None
        if p := _POWER_UNIT.match(after):
            return ThresholdBasis.ABSOLUTE, f"10^{p.group(1)}/{p.group(2)}"
        if s := _SLASH_UNIT.match(after):
            return ThresholdBasis.ABSOLUTE, re.sub(r"\s+", "", s.group(1))
        if b := _BARE_UNIT.match(after):
            return ThresholdBasis.ABSOLUTE, re.sub(r"\s+", "", b.group(1))
        return None
    return None


def paired_parameter(quote: str, parameter: str) -> str | None:
    """The other parameter when the quote states one limit for two ("ALT or AST > 8").

    Args:
        quote: The exact protocol text.
        parameter: The rule's parameter, e.g. "ALT".

    Returns:
        The other abbreviation ("AST"), or None when the quote names no such pair
        or the rule's parameter is not one of the two.
    """
    p = parameter.strip().lower()
    for m in _PAIR.finditer(quote):
        a, b = m.group(1), m.group(2)
        if p == a.lower():
            return b
        if p == b.lower():
            return a
    return None


def apply_criterion(rule: Rule, criterion: str) -> tuple[Rule, list[str]]:
    """Put an eligibility criterion in the form "the condition that excludes".

    Args:
        rule: The rule with the comparator as written in the protocol.
        criterion: "inclusion", "exclusion" or anything else (left unchanged).

    Returns:
        The rule (changed or not) and a list of the changes made.
    """
    changes: list[str] = []
    update: dict[str, Any] = {}
    if criterion == "inclusion":
        inverse = _INVERSE.get(rule.comparator)
        if inverse is not None:
            update["comparator"] = inverse
            changes.append(
                f"inclusion criterion: comparator {rule.comparator.value} -> {inverse.value} "
                "(the condition that excludes)"
            )
    if criterion in ("inclusion", "exclusion"):
        if rule.action != RuleAction.EXCLUDE:
            update["action"] = RuleAction.EXCLUDE
            changes.append(f"eligibility criterion: action {rule.action.value} -> exclude")
        if rule.timepoint != "screening":
            update["timepoint"] = "screening"
            changes.append(f"eligibility criterion: timepoint {rule.timepoint} -> screening")
    return (rule.model_copy(update=update) if update else rule), changes


def normalize_rule(rule: Rule, quote: str, criterion: str) -> tuple[list[Rule], list[str]]:
    """All conversions for one AI-extracted rule.

    Args:
        rule: The rule as the AI returned it.
        quote: Its exact quote from the protocol.
        criterion: What the AI said the sentence is (inclusion / exclusion / other).

    Returns:
        One rule, or two when the quote covers a pair of parameters, plus the list of
        changes made (empty when the AI's rule was already canonical).
    """
    rule, changes = apply_criterion(rule, criterion)

    amount = read_amount(quote, rule.threshold)
    if amount is not None:
        basis, unit = amount
        if basis != rule.threshold_basis or (unit or None) != (rule.unit or None):
            old = f"{rule.threshold_basis.value} {rule.unit or ''}".strip()
            new = f"{basis.value} {unit or ''}".strip()
            changes.append(f"unit read from the quote: {old} -> {new}")
            rule = rule.model_copy(update={"threshold_basis": basis, "unit": unit})

    rules = [rule]
    other = paired_parameter(quote, rule.parameter)
    if other is not None:
        rules.append(rule.model_copy(update={"parameter": other, "loinc_code": None}))
        changes.append(f"quote names {rule.parameter} and {other}: one rule for each")
    return rules, changes


def rule_identity(rule: Rule) -> str:
    """A string that is equal for two rules that say the same thing (for de-duplication)."""
    return rule.model_dump_json()
