# Lab feed CSV format

One **rule per row**, in the same shape as a rule extracted from the protocol, so the two
can be compared part by part. Download a blank file from
`GET /api/v1/lab-feed/template.csv`, or one pre-filled with a workflow's field keys from
`GET /api/v1/workflows/{id}/lab-feed-template.csv` (after its field spec is confirmed).

UTF-8, comma-separated, header row first. Column names are case-insensitive; order does
not matter.

| Column | Required | Values | Example |
|---|---|---|---|
| `field_key` | yes | a key from the confirmed field spec (lowercase snake_case) | `alt_hepatotoxicity_stop` |
| `parameter` | yes | lab test name | `ALT` |
| `comparator` | yes | `>` `>=` `<` `<=` `=` `between` (also `≥` `≤`) | `>` |
| `threshold` | yes | a number | `3` |
| `threshold_basis` | yes | `absolute`, `xULN`, `xLLN`, `xBaseline` (any case) | `xULN` |
| `action` | yes | `exclude`, `interrupt_dosing`, `reduce_dose`, `discontinue`, `repeat_test`, `monitor` | `interrupt_dosing` |
| `threshold_high` | for `between` | a number, not below `threshold` | |
| `unit` | for absolute thresholds | e.g. `10^9/L`, `g/dL`, `U/L`, `mL/min` | |
| `timepoint` | no (default `any`) | `screening`, `cycle1_day1`, `any` … | `any` |
| `loinc_code` | no | LOINC code; when both sides have one it decides the parameter match | `1742-6` |
| `action_detail` | no | free text | `resume when <= 1.5 x ULN` |

```csv
field_key,parameter,comparator,threshold,threshold_basis,action,threshold_high,unit,timepoint,loinc_code,action_detail
alt_hepatotoxicity_stop,ALT,>,3,xULN,interrupt_dosing,,,any,1742-6,resume when <= 1.5 x ULN
alt_hepatotoxicity_stop,ALT,>,5,xULN,discontinue,,,any,1742-6,
platelets_eligibility,Platelets,<,100,absolute,exclude,,10^9/L,screening,777-3,
```

A field with several conditions is several rows with the same `field_key`.

**On upload** every line is checked; any problem rejects the file with a list such as
`Line 4: threshold: Input should be a valid number`. Rows whose `field_key` is not in the
field spec are ignored and listed in the activity log (`consistency.completed`).
