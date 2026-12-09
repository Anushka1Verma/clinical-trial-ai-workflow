# Phase 1: from four files to a validated dataset

Phase 1 turns the CRF template, SAP template, protocol PDF and lab feed CSV into a
**validated dataset**: for every lab-rule field the templates need, the rule(s) both the
protocol and the lab feed agree on, a reviewer's correction, or an explicit bypass.

```
 CRF.docx ─┐                                     ┌──────────────────────────┐
 SAP.docx ─┴─▶ 1 read templates ─▶ 2 LLM drafts ─▶│ field spec (a person     │
               (code)              field spec     │ confirms; reused later)  │
                                                  └────────────┬─────────────┘
 protocol.pdf ─▶ 3 Docling → JSON → passages ─▶ 4 search ─▶ 5 LLM rules ─▶ 6 verify ─┐
                 (code)                          (code)      per field      (code)   │
 lab_feed.csv ─▶ 7 read rows as rules (code) ─────────────────────────────────────────┤
                                                                                      ▼
                         8 compare field by field (code) ─▶ match ─▶ validated field
                                                         └▶ differs / missing ─▶ ticket
                         9 review: use protocol | use lab feed | correct | bypass
                           or fix a file and re-run ──────────────────▶ back to step 1*
                        10 all fields validated ─▶ validated dataset (JSON) ─▶ Phase 2
```
\*Steps 1–2 are skipped on a re-run when the templates are unchanged.

AI is used in exactly two places (steps 2 and 5). Each is followed by a check in code
(dropping invented fields; verifying quotes and numbers) and, for the field spec, a person.

## The shared shape: a rule

Protocol and lab feed are compared as the same object, `contracts.Rule`:

| Part | Example | Notes |
|---|---|---|
| `parameter` | ALT | compared case-insensitively; LOINC decides when both sides have one |
| `loinc_code` | 1742-6 | optional |
| `comparator` | `>` | `>`, `>=`, `<`, `<=`, `=`, `between` |
| `threshold` / `threshold_high` | 3 / – | `threshold_high` only for `between` |
| `threshold_basis` | xULN | `absolute`, `xULN`, `xLLN`, `xBaseline` |
| `unit` | 10^9/L | for absolute thresholds; converted when comparable (10 g/dL = 100 g/L) |
| `timepoint` | any | e.g. screening, cycle1_day1 |
| `action` | interrupt_dosing | `exclude`, `interrupt_dosing`, `reduce_dose`, `discontinue`, `repeat_test`, `monitor` |
| `action_detail` | resume when ≤ 1.5 × ULN | free text, compared after normalising symbols, case and spaces |

A field can have several rules (e.g. interrupt at 3× ULN, discontinue at 5× ULN).

## Step by step

| # | Step | Where | AI? | Output |
|---|---|---|---|---|
| 1 | Read both .docx templates into numbered items: each paragraph and table row, with its heading path and table/row position | `pipeline/templates.py` | no | `TemplateItem`s |
| 2 | Send the items in batches; the LLM lists the lab-rule fields, each tied to item numbers. Fields pointing at no real item are dropped; duplicates merged | `pipeline/field_spec.py` | **yes** | draft `FieldSpec`s |
| – | A person reviews/edits and confirms (`/field-spec`). Confirmed specs are reused for re-runs and for any workflow with byte-identical templates | `pipeline/spec_store.py` | no | confirmed spec |
| 3 | Docling converts the PDF (layout + tables, page numbers) to JSON, saved as an artifact; its chunks are merged into section-sized passages | `pipeline/protocol.py` | layout models, no LLM | passages |
| 4 | For each field, rank passages by keywords (BM25) and, if configured, by meaning (embeddings) | `pipeline/search.py` | no (embeddings optional) | top 5 passages |
| 5 | The LLM fills in the field's rules from those passages only, with passage id and an exact quote | `pipeline/extraction.py` | **yes** | rule drafts |
| 6 | Each rule is checked: cited passage was shown; quote is in it (every number in the quote too); threshold appears in the quote. Failures are kept but marked unverified and never matched | `pipeline/extraction.py` | no | verified rules |
| 7 | Read the lab feed CSV: one rule per row (format: [lab-feed-format.md](lab-feed-format.md)). Checked line by line already at upload | `pipeline/lab_feed.py` | no | lab rules |
| 8 | Per field: pair the rules of both sides, compare every part. Equal → matched; else a ticket naming each differing part, or `missing_in_protocol` / `missing_in_lab_feed` / `missing_in_both` | `pipeline/consistency.py` | no | validated fields, tickets |
| 9 | Reviewer resolves each ticket with a reason, or replaces a file and re-runs | `pipeline/review.py`, `pipeline/runs.py` | no | decisions in the audit trail |
| 10 | When nothing is open, write the dataset JSON (SHA-256 recorded) and move to CRF generation | `pipeline/dataset.py` | no | validated dataset |

Jobs, stages and the API around these steps: [architecture.md](architecture.md).
Every function and its parameters: [reference.md](reference.md) (generated from the code).

## The validated dataset

`GET /api/v1/workflows/{id}/dataset`:

```json
{
  "workflow_id": 7, "protocol_number": "ONC-204", "run": 2,
  "source_files": {"protocol": {"filename": "protocol_v3.pdf", "sha256": "…"}, "…": {}},
  "summary": {"matched": 14, "corrected": 2, "bypassed": 1, "total": 17},
  "fields": [
    {
      "key": "alt_hepatotoxicity_stop", "label": "ALT hepatotoxicity rule",
      "status": "matched", "source": "both",
      "rules": [{"parameter": "ALT", "comparator": ">", "threshold": 3.0,
                 "threshold_basis": "xULN", "timepoint": "any",
                 "action": "interrupt_dosing", "action_detail": "…"}],
      "evidence": {"protocol": [{"page": 45, "section": "6.2 Hepatic toxicity", "quote": "…"}],
                   "lab_feed": [{"line": 2}]},
      "ticket": null, "resolution": null
    },
    {"key": "crcl_discontinue", "status": "bypassed", "rules": null,
     "ticket": "TCK-0012",
     "resolution": {"action": "bypass", "reason": "Under query with sponsor", "by": "…", "at": "…"}}
  ]
}
```

`rules: null` means bypassed: the CRF leaves that field blank.

## Running it for real

- **LLM:** Ollama Cloud is configured in `.env` (`OLLAMA_API_KEY`, model `glm-5.3-flash`).
  Check the connection with `python -m concord.llm`. The account needs usage credits.
- **PDF conversion:** `pip install -e ".[docling]"`. The first conversion downloads Docling's
  layout and table models (a few hundred MB) from Hugging Face.
- **Scanned PDFs:** set `CONCORD_PDF_OCR=true`.

## Known limits

- Only lab-rule fields are extracted; other template fields (titles, visit schedules) are
  Phase 2's job.
- Units of different substances (mg/dL vs mmol/L) are never converted.
- Accuracy on real protocols has not been measured yet. Build a small hand-checked set
  (2–3 protocols, their correct rules) before trusting the output; it is also how to
  compare models or prompts.
