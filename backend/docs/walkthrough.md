# Phase 1 code walkthrough

This guide follows the data through Phase 1 in the order it moves, from the uploaded files to the validated dataset. For each step it gives:

- the file
- what goes in and what comes out
- whether code or the AI does the work
- what each function does, in plain words

The function-by-function list is in [reference.md](reference.md). This document explains how those functions fit together.

The example output comes from a real run on protocol **APD334-302** (etrasimod, ulcerative colitis). Its lab feed and the optional CRF and SAP templates are synthetic; see [Real run](#real-run-apd334-302) at the end.

**The one rule to remember: the protocol defines the fields.** The CRF and SAP must carry every lab rule the protocol states. The CRF and SAP templates are optional. When they are uploaded they are an add-on and a guard: they catch a field the AI missed in the protocol, and a field they ask for that the protocol does not state is still added and flagged for a person. When neither template is uploaded, the protocol alone defines the fields, and Phase 2 and 3 still generate the CRF and SAP from the validated dataset.

---

## The idea in one picture

```
Protocol (.pdf) ──► 1 Parse (Docling, once) ──► passages
                                                   │
                                                   ▼
                               2 Field spec: the AI lists the protocol's lab rules (code checks them)
CRF template (.docx) ┐ optional    ▲  + the AI lists what the templates ask for
SAP template (.docx) ┴─────────────┘  combine: protocol fields + template matches + template-only fields
                                                   │
                                                   ▼
                                             person confirms
                                                   │
                         3 Search ─► 4 Extract (AI) ─► 5 Verify (code)
                                                              │
Lab feed (.csv) ──────────► 6 Read + validate ─────────────┐  │
                                                           ▼  ▼
                                              7 Consistency check
                                                │              │
                                        all fields agree   differences
                                                │              ▼
                                                │        8 Tickets ─► person decides
                                                ▼              │
                                        9 Validated dataset ◄──┘
```

**The AI is used in three places:** step 2 lists the protocol's fields (and, only when templates are uploaded, the fields the templates ask for), and step 4 reads protocol passages. Everything else is ordinary code that gives the same answer every time. Every AI result is checked before it is used:

- **Step 2:** code drops any field that cites a passage or template item that doesn't exist, the protocol's own heading decides screening vs on-treatment, and a person confirms the field spec.
- **Step 4:** code checks that every quote is really in the protocol (step 5), and the lab feed must agree with the result (step 7).

---

## How the app is put together

| Part | File(s) | What it does |
|---|---|---|
| API | `api/main.py`, `api/routes/*.py` | The HTTP endpoints the frontend calls: upload files, start a run, confirm the spec, resolve tickets, download the dataset. |
| Worker | `worker.py`, `queue.py` | A separate process that runs the slow steps (AI calls, PDF parsing) as **jobs**, so the API always answers at once. |
| Pipeline | `pipeline/*.py` | The steps themselves. |
| Data | `models.py` (database tables), `contracts.py` (shapes of rules, fields, events), `schemas.py` (shapes of API requests and responses) | What gets stored, and the shape of everything. |
| Settings | `config.py` | Everything adjustable, read from `.env`. |
| LLM client | `llm.py` | The one place that talks to Ollama. |

**Why a job queue.** Parsing a 135-page PDF took 4.4 minutes in this run, and each AI call takes seconds to a minute. An HTTP request can't wait that long, so:

- The API **enqueues a job** (`queue.enqueue`) in the same database transaction that changes the workflow. A job is therefore never lost and never created for a change that didn't happen.
- The worker **claims** one job at a time (`queue.claim_next`). It uses an `UPDATE … WHERE status='queued'`, so two workers can never take the same job.
- The worker runs the job's **handler** (`pipeline/handlers.py`) inside one transaction. If the handler fails, nothing it wrote is kept, and the job is retried with a growing wait (`queue.mark_failed`).
- Some errors can't be fixed by trying again: a bad file, a wrong API key, no credits. For those, `worker.is_permanent` fails the job immediately and tells the user why.

**Workflow states.** Each workflow has a **stage** and a **status**. The stages run `files → field_spec → extraction → consistency_check → crf_generation → …`. The status is one of `running`, `needs_review`, `waiting` or `failed`. Only `stages.transition()` changes either one, and every change is recorded as an event. Those events are the audit trail and drive the notifications.

---

## Step 0: Upload and start

**Files:** `api/routes/files.py`, `pipeline/runs.py`

- `PUT /workflows/{id}/files/{kind}` stores a file. **Code** checks it on upload, so a bad file is rejected straight away rather than failing later:
  - the protocol must start with `%PDF`
  - the lab feed must pass every row check (step 6)
  - a template, if one is uploaded, must open as a Word document
- `POST /workflows/{id}/start` calls `runs.start_run()`. It checks that the **protocol and lab feed** are there (`runs.missing_files`, using `contracts.REQUIRED_FILES`; the templates are optional and never "missing"), raises the **run number** (`run_no`), and queues the first job.

**Re-runs.** After someone replaces a file (for example a corrected protocol), `POST /workflows/{id}/rerun`:
1. marks the open tickets **superseded**
2. starts run 2
3. links each new ticket to the earlier decision on the same field (`previous_ticket_id`)

Nothing from run 1 is deleted.

---

## Step 1: Parse the protocol (PDF → JSON → passages)

**Files:** `pipeline/protocol.py`, `handlers.protocol_passages`

**In:** the protocol PDF. **Out:** the full document as JSON, kept as an audit artifact, plus **passages** cut from it.

- **`DoclingParser.parse()`** uses **Docling**, an open-source layout model that runs locally rather than an LLM. It finds headings, paragraphs, lists and **table structure**, and turns the PDF into a structured document. That document is saved as the `protocol_json` artifact.
- Docling's chunker produces one chunk per paragraph or table. Each chunk keeps its heading path and page numbers.
- **`merge_chunks()`** joins small neighbouring chunks of the same section into passages of up to about 2,000 characters. This keeps a threshold sentence together with the action that follows it. Passages that are too long are split at sentence boundaries.

**Parsed once.** `handlers.protocol_passages()` saves the passages as a second artifact (`protocol_passages`), tagged with the PDF's SHA-256. The field spec step and the extraction step both need them, and so does a re-run with the same PDF; they all read the saved copy. Only a new protocol upload is parsed again.

**This run:** 135 pages became 317 passages in 261 s on the CPU. Superscripts come out flattened: `× 10⁹/L` becomes `× 10 9 /L`.

---


## Step 2: Field spec (the protocol defines it; templates add and guard)

**Files:** `pipeline/discovery.py`, `pipeline/templates.py`, `pipeline/field_spec.py`, `pipeline/spec_store.py`, handler `handle_build_field_spec`

**In:** the protocol's passages, plus the CRF and SAP templates if they were uploaded. **Out:** a list of fields. Each field is one lab rule the CRF and SAP must carry, such as `alt_ast_eligibility`, and records **where it was found** (`found_in`: `protocol`, `template` or `both`), with the protocol pages and the template rows.

**2a. Find the fields in the protocol** (`discovery.discover_fields`; always runs)

1. **`discovery.is_candidate()`** (code) keeps only passages that could state a lab rule: a comparison (`<`, `≥`, "greater than"), a number, and a lab term ("ULN", "platelet", "/µL"). In APD334-302 that is 14 of 266 searchable passages, so the AI reads about 23,000 characters instead of 135 pages. The Summary of Changes is already left out (`search.searchable`).
2. **The AI** gets those passages in batches of about 9,000 characters (`discovery_batch_chars`) and lists every lab rule field: key, label, lab test, timepoint, search words, and the **passage numbers** that state it.
3. **Code checks the answer:**
   - a field citing no passage the AI was shown is dropped (it made it up);
   - a field whose test is not a laboratory test is dropped (`discovery.is_lab_test`): `qwen3:8b` also listed heart rate, blood pressure, QTcF, FEV1, tuberculosis and hepatitis from the exclusion criteria, although the prompt says to skip them;
   - the protocol's own heading decides the timepoint: a field stated under "Inclusion" or "Exclusion" is a **screening** field, whatever the AI said (`normalize.criterion_from_section`, the same check as in step 5);
   - the same field found twice, e.g. in the synopsis and in section 4.1, is merged into one (`discovery.field_identity` / `same_identity`: same timepoint, and one test name's words contain the other's). Test names are compared loosely by `normalize.lab_test_words`: plurals and generic words ("count", "serum") are ignored and standard abbreviations count as the full name, so "Platelets" = "Platelet count", "Hemoglobin A1c" = "HbA1c", "absolute neutrophil count" = "ANC", but "Hemoglobin" ≠ "HbA1c";
   - where the protocol states it is written from the real passages, e.g. `p. 5 (Synopsis); p. 31 (4.1 Inclusion Criteria)`, never from the AI's words.

**2b. Read the templates** (only if a CRF or SAP template was uploaded)

1. **`templates.read_templates()`** (code) reads the `.docx` files into numbered **items**: one per paragraph and one per table row, in reading order.
   - Each item records the heading path above it and where it sits, e.g. `[17] CRF > 3 Eligibility > 3.2 Chemistry > Table 3, row 3: ALT / AST | x ULN | ____ (columns: Test | Unit | Eligibility limit | Consequence)`.
   - Table rows carry their column names, so a row such as `| ____ |` still makes sense on its own.
   - `_blocks()` also looks inside Word content controls, which form templates often use.
2. **`field_spec.template_fields()`** (**AI**) sends the items, 60 at a time, asking where the templates ask for a lab rule. **`field_spec._merge()`** (code) drops fields whose item numbers don't exist, merges duplicates, and writes each field's template location from the real items.

**2c. Combine** (`field_spec.combine`, code)

| Case | Result | Why |
|---|---|---|
| The protocol states it and a template asks for it | one field, `found_in: both`, with the **template's key** | the form's own field name is used |
| The protocol states it, no template asks for it | kept, `found_in: protocol` | the protocol requires it, so the CRF and SAP must carry it |
| A template asks for it, the protocol does not state it | kept, `found_in: template` | the guard: the CRF and SAP still carry it, and step 7 opens a `missing_in_protocol` ticket so a person decides |
| No templates uploaded | the protocol's fields, unchanged | the protocol alone defines the fields |

Fields are matched by `field_spec.same_field()`: the lab test words of one must all appear among the other's words, and the timepoints must agree (a screening limit and an on-treatment rule for the same test are two fields). Several template rows can join one protocol field: the CRF row and the SAP row for the liver stopping rule become one field, with both template locations and source "both".

4. The workflow waits at `field_spec / needs_review`. A person reviews the spec, edits it if needed (`PUT /field-spec`), then confirms it (`POST /field-spec/confirm`).

**Reuse.** The spec is tied to a **fingerprint** of the input files (`field_spec.spec_fingerprint`: a SHA-256 hash of the protocol and of each template, or "" for one not uploaded). On a re-run with the same files (e.g. only the lab feed was fixed), or in another study with byte-identical files, the confirmed spec is reused and the AI isn't called (`spec_store.find_confirmed`).

**A new protocol version.** When the protocol changes (an amendment), the fields are found again. `combine()` carries over the previously confirmed fields: a field that is still there keeps the reviewer's key, label and description; a confirmed field the new version no longer states is kept with the note "Not found in this protocol version", so its removal shows up as a ticket instead of disappearing silently. The spec goes back to the reviewer, who only checks what is new.

**Why a person confirms it.** The field keys become the join key for everything after this step: the lab feed's `field_key` column, the tickets and the dataset. A wrong or missing field here would carry through the whole run.

---

## Step 3: Find the relevant passages for each field

**File:** `pipeline/search.py`

**In:** one field. **Out:** the 5 most relevant passages.

- **`searchable()`** first removes sections that must never supply rules. The main one is the amendment's **Summary of Changes**, which quotes old limits ("Prior version allowed ALT … ≤ 3.0 × ULN"); here that's 51 passages.
- **`PassageIndex.search()`** ranks passages with **BM25** keyword search. BM25 suits exact terms like "ALT", "ULN" and "platelet". The query is built from the field's label, lab test, description and search words (`extraction.build_query`).
- Search by meaning (embeddings) can be added through a setting. The two rankings are then combined by **reciprocal rank fusion**: each passage scores `1/(60 + rank)` in each list, and the scores are added.

**Why search at all.** The model only sees about 5 passages per field rather than the whole 135 pages. That's faster, fits a small local model's memory, and makes the AI's answer easy to check.

---

## Step 4: Extract the rules (AI copies)

**File:** `pipeline/extraction.py` (`extract_field`, `SYSTEM_PROMPT`)

**In:** one field (with its description and timepoint) plus its 5 passages.
**Out:** rules, each with the passage number and an **exact quote**.

The model is asked to **copy, not convert**. It reports the comparator, threshold and action exactly as written, and says whether the sentence is an inclusion criterion, an exclusion criterion or neither. A rule has fixed parts (`contracts.Rule`):

| Part | Example |
|---|---|
| parameter | ALT |
| comparator | `>` `>=` `<` `<=` `=` `between` |
| threshold (and threshold_high for `between`) | 2 |
| threshold_basis | `absolute`, `xULN`, `xLLN`, `xBaseline` |
| unit (absolute only) | `10^9/L` |
| timepoint | `screening`, `any`, … |
| action | `exclude`, `interrupt_dosing`, `reduce_dose`, `discontinue`, `repeat_test`, `monitor` |
| action_detail | "for > 2 weeks" |

The answer has to fit this shape exactly. On a local model the Ollama server enforces the shape (`llm_enforce_schema`). Otherwise `llm.chat_json()` checks the reply and asks again with the error, up to 2 more times.

**Why "copy, not convert".** In the first real run the prompt asked qwen3:8b to turn inclusion criteria into their excluding form, read the units and split "ALT or AST" into two rules. It didn't do these reliably, and all 12 fields got tickets. Copying is something even a small model does well. The conversions are now done by code (step 5), which does them the same way every time.

---

## Step 5: Verify, then convert (code)

**Files:** `pipeline/extraction.py` (`verify`, `quote_in_passage`, `threshold_in_quote`, `dedupe`) and `pipeline/normalize.py`

**Checks.** A rule that fails any of these is kept and shown to the reviewer with the reason, but it is never used for matching.

1. **The cited passage was one the AI was shown.**
2. **The quote really is in the protocol.** Text is normalized first (`×`→`x`, `≤`→`<=`, case, spaces), then matched exactly. A near-match is allowed only for quotes of at least 20 characters, and only if *every number in the quote is also in the passage*; otherwise "< 40" would pass for "< 30". If the quote is in a neighbouring passage the AI was also shown, because Docling split the section in two, the rule is accepted with the corrected passage.
3. **The threshold number appears in the quote.**
4. **The rule fits the field** (`normalize.field_mismatch`). Its test must be named by the field, so an ALC rule can't fill an ANC field, and its timepoint must match the field's, so an on-treatment rule can't fill a screening field.

**Conversions** (`normalize.normalize_rule`). Every change is listed in the rule's evidence under `normalized`, so the reviewer can see what code changed:

- **Inclusion or exclusion** is decided by **the protocol's heading** (`criterion_from_section`), e.g. "Other general inclusion criteria" or "Exclusions related to general health". The AI's answer is used only when there is no heading, because in testing qwen3:8b called liver stopping rules "exclusions".
- **An inclusion criterion is turned into the condition that excludes:** `platelet count ≥ 100` becomes `< 100 → exclude`, at timepoint `screening`.
- **Unit and basis are read from the quote** right after the number (`read_amount`): `1.5 × 10 9 /L` → `10^9/L`, `2.0 × ULN` → `xULN`, `8 g/dL` → `g/dL`, `200 cells/µL`, `9%`.
- **"ALT or AST > 8 × ULN" becomes two rules** (`paired_parameter`).
- **The same rule found twice** (the synopsis on page 5 repeats the criteria on page 31) is kept once, and its evidence lists both pages (`dedupe`).

## Step 6: Read the lab feed (code)

**File:** `pipeline/lab_feed.py`. Format: [lab-feed-format.md](lab-feed-format.md)

- One CSV row is one rule, **with the same parts as a protocol rule**, so the two can be compared directly. Several rows can share a `field_key`.
- **`read_lab_feed()`** reads the file with pandas, treating every cell as text. It accepts common spellings (`≥`, `XULN`, `Interrupt Dosing`) and validates each row as a `Rule`. Every problem is reported with its line number, e.g. `Line 4: threshold: Input should be a valid number`.
- This runs **at upload**, so a bad file is rejected before anything starts.

---

## Step 7: Consistency check (code)

**File:** `pipeline/consistency.py`, handler `handle_check_consistency`

Your definition: *consistent = the field-by-field rules and actions in the protocol and the lab feed are exactly the same.*

For each field, `compare_field()` takes the **verified** protocol rules and the lab feed rules:

| Situation | Outcome |
|---|---|
| neither side has rules | `missing_in_both` |
| only the lab feed has rules | `missing_in_protocol` |
| only the protocol has rules | `missing_in_lab_feed` |
| both have rules | pair them up and compare each part → `match` or `rule_mismatch` |

- **`pair_rules()`** matches each protocol rule to its closest lab rule, taking the pairs with the fewest differing parts first. A rule left without a partner counts as a difference.
- **`compare_rules()`** compares the parts one by one. Action details are free text written by different people, so only **the numbers in them** are compared ("for > 2 weeks", "ALC > 500").
  - **parameter:** by LOINC code when both sides have one, otherwise by normalized name
  - **comparator** and **basis**
  - **threshold:** relative thresholds (`xULN`) as plain numbers. Absolute ones are converted with **pint** when the units differ, so `0.8 × 10^9/L` equals `800 cells/µL` and `8 g/dL` equals `80 g/L` (`same_amount`, `to_quantity`).
  - **timepoint**, **action** and **action_detail**
- The result is a list of differences such as `threshold: protocol "2 xULN" vs lab "3 xULN"`.

A field that matches becomes a **validated field**. Any other outcome opens a **ticket**.

---

## Step 8: Tickets and review (a person decides)

**Files:** `pipeline/review.py`, `api/routes/tickets.py`

A ticket shows both sides' rules, with page, quote and verified/unverified for the protocol side and line numbers for the lab feed side, plus the exact differences. The reviewer chooses one of four actions (`resolve_ticket`) and **must give a reason**, which goes into the audit trail:

| Action | The field becomes |
|---|---|
| `use_protocol` | the protocol's verified rules |
| `use_lab_feed` | the lab feed's rules |
| `correct` | rules the reviewer types in |
| `bypass` | empty; the CRF leaves it blank |

Instead of resolving tickets, the reviewer can fix a source file and re-run (step 0).

---

## Step 9: Validated dataset (Phase 1 output)

**File:** `pipeline/dataset.py`

When the last ticket is closed, or when there were no tickets, **`complete_phase1()`**:
- builds the dataset (`build_dataset`): every field with its final rules, its status (matched, corrected or bypassed), where the value came from, its evidence and the review decision
- saves it as a JSON artifact with its SHA-256
- moves the workflow to `crf_generation / waiting`, ready for Phase 2

---

## Running it

```powershell
# from backend\, with the venv active
python scripts\make_samples.py                      # rebuild the synthetic CRF, SAP, lab feed
python scripts\run_phase1.py --protocol C:\path\Prot_000.pdf --local --resolve-demo
```

`run_phase1.py` uses the **same API and worker code** the app runs, in-process and on a fresh database in `runs\apd334-302\`. It writes `report.md` and `validated_dataset.json` there.

`--resolve-demo` closes each ticket with a demo decision so the run reaches the dataset. Leave it off to stop at the open tickets.

`--no-templates` uploads only the protocol and the lab feed, so the protocol alone defines the fields. Add `--out runs/apd334-302-protocol-only` to keep both reports.

The run then replaces the AI's draft spec with the reviewed one in `samples/apd334-302/field_spec_reviewed.json` (what a person would confirm, keyed to the lab feed) and reports how many reviewed fields the draft had found. `--accept-draft` confirms the draft as it is instead.

---

## Real run: APD334-302

**Inputs**
- **Protocol:** the real `Prot_000.pdf`, 135 pages, Amendment 3.0.
- **Synthetic files:** the lab feed and the optional CRF and SAP templates (`samples/apd334-302/`, made by `scripts/make_samples.py`).
- **Model:** `qwen3:8b`, running locally on the laptop GPU through Ollama.

**Timing**

| Step | Time |
|---|---|
| Docling parse (once, then cached) | 261 s, 317 passages |
| Field spec: protocol fields (+ template fields) | 165–180 s, 4 AI calls (+ 1 with templates) |
| Extraction | about 110 s, 12 AI calls (about 9 s per field) |
| Consistency check and dataset | under 1 s |

**The field spec: protocol alone vs protocol + templates** (runs 4 and 5)

| | Protocol only (`--no-templates`) | Protocol + CRF/SAP templates |
|---|---|---|
| Fields found in the protocol | 11 | 11 (6 also asked for by a template) |
| Fields only a template asks for | – | 2: haemoglobin, creatinine clearance |
| Reviewed fields the draft found | 10 of 12 | **12 of 12** |
| Missed | haemoglobin (the AI skipped it), creatinine clearance (not in the protocol) | none |
| Consistency check | 7 / 12 matched, 5 tickets | 7 / 12 matched, 5 tickets |

This is the design working as intended. The protocol defines the fields; the templates are the guard. The AI missed the haemoglobin eligibility limit, and the CRF's haemoglobin row put it back. The CRF asks for creatinine clearance, which the protocol does not state (it uses eGFR), so that field is kept and becomes a `missing_in_protocol` ticket for a person. Reports: [run4_report.md](runs/apd334-302/run4_report.md) (with templates), [run5_protocol_only_report.md](runs/apd334-302/run5_protocol_only_report.md).

Three problems the first attempt at this showed, now handled in code: the 8B model listed non-lab rules (heart rate, FEV1, hepatitis), listed eGFR twice under two spellings, and the CRF and SAP rows for the same liver rule became two fields.

**The planted differences, and what the run found**

| Field | Planted in the lab feed | Result |
|---|---|---|
| `alt_ast_eligibility` | the pre-amendment limit, 3 × ULN (now 2 × ULN) | ticket: threshold `2 xULN` vs `3 xULN`, for both ALT and AST |
| `hba1c_exclusion` | row left out | ticket: missing in lab feed |
| `crcl_eligibility` | lab uses creatinine clearance, the protocol uses eGFR | ticket: missing in protocol; the eGFR rule is shown, flagged "different test" |
| `lymphocyte_eligibility` | 800 cells/µL instead of 0.8 × 10⁹/L | matched after unit conversion |
| `hemoglobin_eligibility` | 80 g/L instead of 8 g/dL | matched after unit conversion |

**Two tickets that were not planted.** Both are real nuances a reviewer should see:
- **`liver_injury_stopping`:** the protocol has two more stopping rules, "ALT or AST > 3 × ULN **and** bilirubin > 2 × ULN" and "… with symptoms". The lab feed doesn't have them. The model also left out "for > 2 weeks" on the 5 × ULN rule. The rule format holds one test per rule, so a combined condition can only go in the action detail. This is a known limit.
- **`alc_interruption`:** the protocol's "re-initiate only when ALC > 500" was extracted as a separate rule, while the lab feed has it as the detail of the < 200 rule. The meaning is the same, but the structure differs.

**The same run before and after the fixes**

| Run | Matched | Tickets | What changed |
|---|---|---|---|
| 1 | 0 / 12 | 12 | AI asked to convert inclusion criteria, units and pairs itself |
| 2 | 3 / 12 | 9 | code converts; AI still labels inclusion/exclusion |
| 3 | 7 / 12 | 5 (3 planted + 2 real) | heading decides inclusion/exclusion; rules must fit their field |
| 4 | 7 / 12 | 5 (3 planted + 2 real) | the protocol defines the fields; templates matched in |
| 5 | 7 / 12 | 5 (3 planted + 2 real) | protocol only, no templates |

The reports are in [docs/runs/apd334-302/](runs/apd334-302/): [run1_report.md](runs/apd334-302/run1_report.md), [run2_report.md](runs/apd334-302/run2_report.md), [run3_report.md](runs/apd334-302/run3_report.md), [run4_report.md](runs/apd334-302/run4_report.md), [run5_protocol_only_report.md](runs/apd334-302/run5_protocol_only_report.md) and the run-3 dataset [run3_validated_dataset.json](runs/apd334-302/run3_validated_dataset.json). (Running the script locally writes fresh copies to `runs/apd334-302/`, which git ignores.)

---

## Questions you will be asked

**If the protocol defines the fields, why accept templates at all?**
- The protocol is the source of truth: every lab rule it states becomes a field, whether or not a template asks for it.
- A template is a **guard** against the AI missing a field: if the CRF asks for a test the AI didn't find in the protocol, the field is still added, and step 7 opens a `missing_in_protocol` ticket, so a person either finds the rule in the protocol or decides the form shouldn't have it.
- It also gives the form's own field names (keys) and where each field sits in the CRF/SAP, which Phase 2 and 3 use for layout.
- Without templates nothing breaks: the protocol alone defines the fields, and the CRF and SAP are generated from the validated dataset.

**Why an LLM and not classic NLP?**
- Classic NLP means regex, rule-based parsers and trained entity extractors like scispaCy or cTAKES.
- It's good at *finding* things: lab names, numbers, units. That's why code does units, comparators and quote checking here.
- It's poor at *meaning across sentences*: which rule a threshold belongs to, whether a sentence is a stopping rule or background text, "ALT or AST > 3 × ULN **and** bilirubin > 2 × ULN". Each protocol words these differently, and a rule-based system needs new rules for each sponsor.
- An LLM reads them without per-protocol rules.
- So this design uses each where it's strong: **the LLM reads, code converts and checks.**

**Isn't three phases of LLM calls too slow?**
- Measured on a laptop GPU: about 2.5 minutes of AI time for all of phase 1, plus a one-off 4.4-minute PDF parse.
- That's small next to the days a manual CRF/SAP build takes, and the slow part runs in the background worker.
- Ways to keep it low:
  - the AI only sees about 5 passages per field, never the whole PDF
  - the PDF is parsed once and cached
  - a confirmed field spec is reused, with no AI call
  - fields are independent, so they can run in parallel
  - re-runs only redo what changed
  - a GPU server or a cloud model is 5–10× faster
- Phases 2 and 3 should use the AI only where text must be written. SAP calculations are code, not AI.

**Why not just paste the protocol into a chatbot?**
- A chatbot gives an answer you have to trust. This system gives an answer you can **audit**:
  - every value has an exact quote and page, checked by code
  - the lab feed is compared field by field
  - each difference is a ticket with a named reviewer and a reason
  - every step is in an event log
  - the result is a versioned dataset with file hashes
- It runs locally, so confidential protocols never leave the machine.
- It gives the same output for the same input, and it re-runs automatically when a document changes.
- Run 1 above is what an unchecked model produces: 12 fields with problems. Run 3, with the checks, isolated the 3 real discrepancies.
