# Phase 1: from the protocol to a validated dataset

Phase 1 turns the **protocol PDF** and the **lab feed CSV** into a **validated dataset**:
for every lab-rule field the protocol defines, the rule(s) both the protocol and the
lab feed agree on, a reviewer's correction, or an explicit bypass.

**The protocol defines the fields.** The CRF and SAP templates are optional. When they
are given they are an add-on and a guard, never the source:

- a field the protocol states and a template asks for is kept once (the template's key,
  so the form's own name is used): *found in both*;
- a field the protocol states that no template asks for is still a field: the CRF and
  SAP must carry it: *found in protocol*;
- a field a template asks for that the protocol does not state is added too, so the
  CRF and SAP still carry it, and the consistency check then opens a
  `missing_in_protocol` ticket a person must decide: *found in template*.

With no templates at all, the field list is exactly what the protocol states, and
Phase 2/3 generate the CRF and SAP from the validated dataset alone.

```
 protocol.pdf ─▶ 1 Docling → JSON → passages (code; parsed once, reused)
                       │
                       ├─▶ 2 pick candidate passages (code) ─▶ 3 LLM lists the protocol's fields
                       │                                       ─▶ checks (code)
 CRF.docx ┐ optional   │
 SAP.docx ┴─▶ 4 read items (code) ─▶ 5 LLM lists the fields the templates ask for
                       │
                       ▼
                 6 combine (code): protocol fields + template matches + template-only fields
                   (+ fields confirmed in the last run, carried over)
                       ▼
                 ┌─────────────────────────────────────┐
                 │ field spec: a person confirms it;   │
                 │ reused while the files are the same │
                 └──────────────────┬──────────────────┘
                       ▼
                 7 search per field (code) ─▶ 8 LLM rules per field ─▶ 9 verify (code)
 lab_feed.csv ─▶ 10 read rows as rules (code) ─────────────────────────────────┤
                                                                              ▼
                 11 compare field by field (code) ─▶ match ─▶ validated field
                                                  └▶ differs / missing ─▶ ticket
                 12 review: use protocol | use lab feed | correct | bypass
                    or fix a file and re-run ─────────────▶ back to step 1*
                 13 all fields validated ─▶ validated dataset (JSON) ─▶ Phase 2
```
\*A re-run with the same protocol and templates (e.g. only the lab feed was fixed) reuses
the confirmed spec and goes straight to step 7. A new protocol version is parsed and its
fields found again, with the previously confirmed fields carried over.

AI is used in three places (steps 3, 5 and 8; step 5 only when templates are given).
Each is followed by checks in code (dropping fields that cite nothing real; verifying
quotes and numbers) and, for the field spec, a person.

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
| 1 | Docling converts the PDF (layout + tables, page numbers) to JSON; its chunks are merged into section-sized passages. Both are saved as artifacts and reused by later steps and re-runs with the same PDF | `pipeline/protocol.py`, `handlers.protocol_passages` | layout models, no LLM | passages |
| 2 | Keep the passages that could state a lab rule: a comparison, a number and a lab term ("platelet count ≥ 100 × 10⁹/L"). Summary-of-changes sections are left out | `pipeline/discovery.py` | no | candidate passages (14 of 266 in APD334-302) |
| 3 | The LLM lists the fields those passages state, each citing passage numbers. Fields citing no passage it was shown, or naming a test that is not a lab test (heart rate, FEV1, hepatitis), are dropped; the protocol's own heading decides screening vs on-treatment; the same field found twice (synopsis + body) is merged; where the protocol states it is recorded | `pipeline/discovery.py` | **yes** | protocol fields |
| 4 | *(only if templates were uploaded)* Read the .docx templates into numbered items: each paragraph and table row, with its heading path and table/row position | `pipeline/templates.py` | no | `TemplateItem`s |
| 5 | *(only if templates were uploaded)* The LLM lists the fields the templates ask for, each tied to item numbers. Fields pointing at no real item are dropped; duplicates merged | `pipeline/field_spec.py` | **yes** | template fields |
| 6 | Combine: match template fields to protocol fields by lab test (abbreviations and plurals compared loosely) and timepoint, several template rows may join one field; keep protocol-only and template-only fields; on a re-run, keep the confirmed keys, labels and descriptions | `pipeline/field_spec.py` (`combine`) | no | draft `FieldSpec`s with `found_in` |
| – | A person reviews/edits and confirms (`/field-spec`). Confirmed specs are reused for re-runs and for any workflow with the byte-identical protocol and templates | `pipeline/spec_store.py` | no | confirmed spec |
| 7 | For each field, rank passages by keywords (BM25) and, if configured, by meaning (embeddings) | `pipeline/search.py` | no (embeddings optional) | top 5 passages |
| 8 | The LLM fills in the field's rules from those passages only, with passage id and an exact quote | `pipeline/extraction.py` | **yes** | rule drafts |
| 9 | Each rule is checked: cited passage was shown; quote is in it (every number in the quote too); threshold appears in the quote. Failures are kept but marked unverified and never matched | `pipeline/extraction.py` | no | verified rules |
| 10 | Read the lab feed CSV: one rule per row (format: [lab-feed-format.md](lab-feed-format.md)). Checked line by line already at upload | `pipeline/lab_feed.py` | no | lab rules |
| 11 | Per field: pair the rules of both sides, compare every part. Equal → matched; else a ticket naming each differing part, or `missing_in_protocol` / `missing_in_lab_feed` / `missing_in_both` | `pipeline/consistency.py` | no | validated fields, tickets |
| 12 | Reviewer resolves each ticket with a reason, or replaces a file and re-runs | `pipeline/review.py`, `pipeline/runs.py` | no | decisions in the audit trail |
| 13 | When nothing is open, write the dataset JSON (SHA-256 recorded) and move to CRF generation | `pipeline/dataset.py` | no | validated dataset |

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

- Only lab-rule fields are found and extracted; other CRF content (demographics, visit
  schedules) is Phase 2's job.
- Field discovery depends on the model: with `qwen3:8b` it finds most, not all, of the
  protocol's lab rules, which is why a person confirms the spec, and why templates,
  when available, are worth uploading as a guard.
- Units of different substances (mg/dL vs mmol/L) are never converted.
- Accuracy on real protocols has not been measured yet. Build a small hand-checked set
  (2–3 protocols, their correct rules) before trusting the output; it is also how to
  compare models or prompts.
