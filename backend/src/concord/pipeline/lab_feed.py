"""Read the lab feed CSV: one rule per row, in the same shape as a protocol rule.

No AI here. The CSV format is ours (docs/lab-feed-format.md), so every row maps
straight onto `contracts.Rule`. Bad rows are reported with their line number; the
upload endpoint rejects a file with any bad row, so the worker only sees clean files.
"""

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
from pydantic import ValidationError

from concord.contracts import FieldSpec, Rule

# Column order of the template; the first six are required in every row.
LAB_FEED_COLUMNS = [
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
REQUIRED_COLUMNS = LAB_FEED_COLUMNS[:6]

# Spellings people type that mean the same thing as our values.
_COMPARATOR_ALIASES = {"≥": ">=", "≤": "<=", "=>": ">=", "=<": "<=", "==": "="}
_BASIS_ALIASES = {"xuln": "xULN", "xlln": "xLLN", "xbaseline": "xBaseline", "absolute": "absolute"}


class LabFeedError(ValueError):
    """The lab feed CSV has problems. `errors` lists them, one per line."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors[:5]) + (" ..." if len(errors) > 5 else ""))
        self.errors = errors


@dataclass(frozen=True)
class LabRow:
    """One valid lab feed row.

    Attributes:
        line: The CSV line number (header is line 1), shown as evidence.
        field_key: Which field of the spec the rule belongs to.
        rule: The rule.
    """

    line: int
    field_key: str
    rule: Rule


@dataclass
class LabFeed:
    """A parsed lab feed: the valid rows and a message for every bad one."""

    rows: list[LabRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _clean_cell(value: str) -> str | None:
    """Trim a cell; empty becomes None."""
    value = value.strip()
    return value or None


def _normalize_row(raw: dict[str, str | None]) -> dict[str, str | None]:
    """Accept common spellings: "≥" for ">=", "XULN" for "xULN", "Interrupt_Dosing" etc.

    Args:
        raw: Cell values by column name (already trimmed).

    Returns:
        The same row with comparator, threshold_basis and action normalized.
    """
    row = dict(raw)
    if row.get("comparator"):
        row["comparator"] = _COMPARATOR_ALIASES.get(row["comparator"], row["comparator"]).lower()
    if row.get("threshold_basis"):
        row["threshold_basis"] = _BASIS_ALIASES.get(
            row["threshold_basis"].lower().replace(" ", ""), row["threshold_basis"]
        )
    if row.get("action"):
        row["action"] = row["action"].lower().replace(" ", "_")
    return row


def _format_error(line: int, exc: ValidationError) -> str:
    """One readable message for a row's validation errors: 'Line 4: threshold: ...'."""
    parts = []
    for err in exc.errors():
        where = ".".join(str(p) for p in err["loc"]) or "row"
        parts.append(f"{where}: {err['msg']}")
    return f"Line {line}: " + "; ".join(parts)


def read_lab_feed(path: Path) -> LabFeed:
    """Read and validate a lab feed CSV.

    Args:
        path: The CSV file (UTF-8, with or without BOM; comma-separated).

    Returns:
        The valid rows and an error message per problem. A missing required column
        makes every row invalid, so it is reported once and no rows are returned.
    """
    try:
        # dtype=str + keep_default_na=False: read every cell as text, never as NaN.
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except (pd.errors.ParserError, UnicodeDecodeError, pd.errors.EmptyDataError) as exc:
        return LabFeed(errors=[f"The file is not a readable CSV: {exc}"])

    df.columns = [str(c).strip().lower() for c in df.columns]
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        return LabFeed(errors=[f"Missing required column(s): {', '.join(missing)}."])

    feed = LabFeed()
    known = [c for c in LAB_FEED_COLUMNS if c in df.columns]
    for i, record in enumerate(df[known].to_dict("records")):
        line = i + 2  # +1 for the header, +1 because lines count from 1
        row = _normalize_row({k: _clean_cell(v) for k, v in record.items()})
        if not any(row.values()):
            continue  # blank line
        key = row.pop("field_key")
        try:
            FieldSpec(key=key or "", label="-")  # reuse the key-format rule
        except ValidationError:
            feed.errors.append(f"Line {line}: field_key {key!r} must be lowercase snake_case.")
            continue
        try:
            # Drop empty optional cells so the Rule's defaults apply.
            rule = Rule.model_validate({k: v for k, v in row.items() if v is not None})
        except ValidationError as exc:
            feed.errors.append(_format_error(line, exc))
            continue
        feed.rows.append(LabRow(line, key, rule))
    if not feed.rows and not feed.errors:
        feed.errors.append("The file has no rule rows.")
    return feed


def check_lab_feed(path: Path) -> LabFeed:
    """Read a lab feed and raise if anything is wrong (used at upload and by the worker).

    Args:
        path: The CSV file.

    Returns:
        The parsed feed, when it has no errors.

    Raises:
        LabFeedError: With every problem found.
    """
    feed = read_lab_feed(path)
    if feed.errors:
        raise LabFeedError(feed.errors)
    return feed


def template_csv(specs: list[FieldSpec] | None = None) -> str:
    """A lab feed CSV to fill in: the header plus example rows.

    Args:
        specs: When given (a confirmed field spec), one starter row per field with
            its key and parameter filled in; otherwise two illustrative examples.

    Returns:
        CSV text.
    """
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=LAB_FEED_COLUMNS, lineterminator="\n")
    writer.writeheader()
    if specs:
        for s in specs:
            writer.writerow(
                {"field_key": s.key, "parameter": s.parameter, "loinc_code": s.loinc_code or ""}
            )
    else:
        writer.writerow(
            {
                "field_key": "alt_hepatotoxicity_stop",
                "parameter": "ALT",
                "comparator": ">",
                "threshold": "3",
                "threshold_basis": "xULN",
                "action": "interrupt_dosing",
                "timepoint": "any",
                "loinc_code": "1742-6",
                "action_detail": "resume when <= 1.5 x ULN",
            }
        )
        writer.writerow(
            {
                "field_key": "platelets_eligibility",
                "parameter": "Platelets",
                "comparator": "<",
                "threshold": "100",
                "threshold_basis": "absolute",
                "action": "exclude",
                "unit": "10^9/L",
                "timepoint": "screening",
                "loinc_code": "777-3",
            }
        )
    return out.getvalue()
