# How the pieces talk to each other

Concord's backend is two processes plus a database:

```
 ┌──────────────┐  REST (JSON)        ┌──────────────┐
 │   Frontend   │ ──────────────────▶ │     API      │  FastAPI, src/concord/api
 │  (React app) │ ◀────────────────── │  (uvicorn)   │
 └──────────────┘  SSE: notifications └──────┬───────┘
                                             │ writes rows + enqueues jobs
                                             │ in ONE transaction
                                             ▼
                                   ┌───────────────────┐
                                   │     Database      │  SQLite (dev) / Postgres (prod)
                                   │ workflows, files, │
                                   │ jobs, events,     │
                                   │ tickets, fields,  │
                                   │ notifications     │
                                   └─────────┬─────────┘
                                             │ claims jobs, writes results,
                                             │ events and next jobs
                                             ▼
 ┌──────────────┐  file paths        ┌──────────────┐  HTTP           ┌──────────────┐
 │ File storage │ ◀───────────────── │    Worker    │ ─────────────▶ │  Local LLM   │
 │ (disk/MinIO) │                    │ concord.worker│               │ Ollama / vLLM│
 └──────────────┘                    └──────────────┘                └──────────────┘
```

**The rule:** the API never does slow work, and the worker never talks to the browser.
They share no memory; everything goes through the database. That keeps them independently
restartable and lets you run several workers later.

## The three kinds of message

All of them are defined in [`src/concord/contracts.py`](../src/concord/contracts.py).

| Message | From → to | Carried by | Example |
|---|---|---|---|
| **Job** | API or worker → worker | `jobs` table | `phase1.extract {workflow_id: 7}` |
| **Event** | API or worker → audit trail | `events` table (append-only) | `ticket.resolved {...}` |
| **Notification** | events → frontend | `notifications` table, pushed over SSE | "ONC-204 needs your review" |

### Jobs (work to do)

| Job type | Enqueued by | Does | Then |
|---|---|---|---|
| `phase1.build_field_spec` | `POST /workflows/{id}/start` or `/rerun` | reuses a confirmed field spec for the same protocol and templates; otherwise parses the protocol (Docling, once per PDF), has the LLM list the protocol's lab-rule fields, and, if CRF/SAP templates were uploaded, matches their fields in and adds the ones the protocol lacks | straight to extraction (reused), or *field spec / needs review* |
| `phase1.extract` | confirming the field spec (or a reused one) | the protocol's saved passages → LLM rules per field, each verified; lab feed CSV → rules | enqueues `phase1.check_consistency` |
| `phase1.check_consistency` | the extract job | compares rules field by field; equal → validated field, otherwise a ticket | *needs review*, or writes the validated dataset → *CRF generation* |

A job is a row: `type`, `payload` (JSON, validated by a Pydantic model), `status`
(`queued → running → succeeded | failed`), `attempts`, `run_after`. A handler runs inside one
transaction: if it raises, nothing it wrote is kept and the job is retried with backoff
(5s, 10s, 20s...). After `CONCORD_JOB_MAX_ATTEMPTS` the workflow is marked **failed** and
the owner is notified. Errors that retrying can't fix fail at once: a bad input file, or an
LLM answer of 401/402/403/404 (wrong key, no credits, unknown model).

Enqueueing happens in the same transaction as the state change that causes it, so you never
get a workflow marked "running" with no job, or a job for a change that was rolled back.

### Events (what happened)

Every state change writes an event: `workflow.created`, `file.uploaded`, `run.started`,
`workflow.stage_changed`, `field_spec.drafted` / `.edited` / `.confirmed`,
`extraction.completed`, `consistency.completed`, `ticket.opened`, `ticket.resolved`,
`tickets.superseded`, `phase1.completed`, `job.failed`. Each records who did it (`actor_id`,
empty for the system), when, and a typed payload. `GET /workflows/{id}/events` is the
activity log / audit trail shown on the workflow page.

### Notifications (what a person should know)

`workflow.stage_changed` events create a notification for the workflow owner when the
workflow moves to a new stage, needs review, fails, or completes. The frontend either
polls `GET /notifications` or opens a Server-Sent Events stream:

```js
const es = new EventSource("/api/v1/notifications/stream?after_id=" + lastSeenId);
es.addEventListener("notification", (e) => showToast(JSON.parse(e.data)));
```

## Workflow states

```
stage:   files ─▶ field_spec ─▶ extraction ─▶ consistency_check ─▶ crf_generation ─▶ sap_computation ─▶ complete
status:  draft    running       running       running               waiting          (Phase 3)
                  needs_review  (confirm)     needs_review ─(all tickets closed)─▶ crf_generation
         failed (any stage)     ◀── re-run (POST /rerun) from field_spec … crf_generation/waiting
```

Only `pipeline/stages.py::transition()` changes a stage: to the next one, or back to
`field_spec` for a re-run. `crf_generation / waiting` is where Phase 1 hands over: the
validated dataset is written then, and Phase 2 adds a job that picks it up.

## One run, end to end

Phase 1 in detail (what each step does, and where AI is used): [phase1.md](phase1.md).

1. `POST /workflows` → `files / draft`.
2. `PUT /workflows/{id}/files/{kind}` for the protocol and the lab feed, and optionally the
   CRF and/or SAP template → each file is checked on upload (real PDF, lab feed CSV valid
   line by line, readable .docx).
3. `POST /workflows/{id}/start` → run 1, `field_spec / running`.
4. Worker: field spec. A confirmed spec for the identical protocol and templates is reused;
   otherwise the protocol is parsed, the LLM lists its lab-rule fields, and any templates
   are matched in → `field_spec / needs_review`. Each field says where it was found
   (`found_in`: protocol, template or both). Notification: "needs your review".
5. Reviewer: `GET/PUT /workflows/{id}/field-spec`, then `POST …/field-spec/confirm`
   → `extraction / running`.
6. Worker: extraction → `consistency_check / running` → consistency check:
   - every field agrees → validated dataset written → `crf_generation / waiting`;
   - otherwise tickets → `consistency_check / needs_review`. Notification: "needs your review".
7. Reviewer: `POST /tickets/{id}/resolve` (`use_protocol | use_lab_feed | correct | bypass`,
   reason required). The last one closed writes the dataset → `crf_generation / waiting`.
   Or fix a source file: `PUT …/files/protocol` then `POST …/rerun` (open tickets are
   superseded; the confirmed field spec is reused when the protocol and templates are
   unchanged; after a new protocol version the fields are found again and the confirmed
   ones carried over, and the spec goes back to review).

## HTTP API (v1)

Interactive docs at `http://localhost:8000/docs` when the API is running.

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/v1/health` | liveness + database check |
| GET | `/api/v1/me` | current user |
| GET / POST | `/api/v1/workflows` | list (filter `?status=`) / create |
| GET | `/api/v1/workflows/{id}` | one workflow: files, missing files, run, open tickets, `can_rerun` |
| PUT | `/api/v1/workflows/{id}/files/{kind}` | upload or replace `protocol`, `lab_feed`, and the optional `crf_template`, `sap_template` |
| GET | `/api/v1/workflows/{id}/files` | uploaded files |
| GET | `/api/v1/files/{file_id}/download` | download a source file |
| POST | `/api/v1/workflows/{id}/start` | start Phase 1 (needs the protocol and lab feed; templates optional) |
| POST | `/api/v1/workflows/{id}/rerun` | run Phase 1 again after replacing a file |
| GET | `/api/v1/workflows/{id}/field-spec` | the field spec (each field with `found_in`, protocol and template locations) and whether it is confirmed |
| PUT | `/api/v1/workflows/{id}/field-spec` | edit the draft (replace the whole list) |
| POST | `/api/v1/workflows/{id}/field-spec/confirm` | confirm it; extraction starts |
| GET | `/api/v1/workflows/{id}/extracted` | raw rules from both sources, with evidence (`?run=`) |
| GET | `/api/v1/workflows/{id}/tickets` | tickets of the current run (`?status=`, `?run=`, `?all_runs=true`) |
| GET | `/api/v1/tickets/{id}` | one ticket: both sides' rules, evidence, and what differs |
| POST | `/api/v1/tickets/{id}/resolve` | resolve or bypass (reason required; `rules` for `correct`) |
| GET | `/api/v1/workflows/{id}/fields` | validated fields so far |
| GET | `/api/v1/workflows/{id}/dataset` | the validated dataset (Phase 1 output) |
| GET | `/api/v1/workflows/{id}/dataset/preview` | the dataset as it stands, pending fields included |
| GET | `/api/v1/workflows/{id}/artifacts` | produced files (protocol JSON and passages, datasets) |
| GET | `/api/v1/artifacts/{id}/download` | download a produced file |
| GET | `/api/v1/lab-feed/template.csv` | blank lab feed CSV with examples |
| GET | `/api/v1/workflows/{id}/lab-feed-template.csv` | lab feed CSV pre-filled with this spec's keys |
| GET | `/api/v1/workflows/{id}/events` | activity log / audit trail |
| GET | `/api/v1/notifications` | notifications (`?unread_only=true`) |
| POST | `/api/v1/notifications/read` | mark some (`{"ids": [...]}`) or all as read |
| GET | `/api/v1/notifications/stream` | live notifications (SSE) |

Errors are `{"detail": "..."}` (plus `"errors": [...]` listing each problem, e.g. every bad
lab feed line) with 404 (unknown id), 409 (wrong state, e.g. uploading while running) or
422 (invalid input, e.g. missing files, no reason given).

## Where the LLM is used

Only inside the worker, through `concord/llm.py` (the `ollama` Python client), for two
jobs: drafting the field spec and pulling rules out of protocol passages. Everything else,
including the match decision, is plain code. Settings (`.env`):

| Setting | Development now | Production |
|---|---|---|
| `CONCORD_LLM_BASE_URL` | `https://ollama.com` (Ollama Cloud) | your own Ollama / vLLM server |
| `OLLAMA_API_KEY` | your Ollama key | not needed on your own server |
| `CONCORD_LLM_MODEL` | `glm-5.3-flash` | an open-weight model you host |
| `CONCORD_LLM_ENFORCE_SCHEMA` | `false` (the cloud can't enforce JSON) | `true` |
| `CONCORD_EMBED_MODEL` | empty (keyword search only) | e.g. `bge-m3` |

**Ollama Cloud sends protocol text to ollama.com.** Use it with test or synthetic
documents; real trial documents belong on a server inside your network.

## Swapping for production

| Now (dev) | Later | What changes |
|---|---|---|
| SQLite | Postgres | `CONCORD_DATABASE_URL`, `pip install -e ".[postgres]"` |
| Local disk | MinIO / S3 | a storage class with the same methods as `LocalStorage` |
| DB job table | Temporal (if you need long waits/visibility) | handlers stay; only `queue.py` + `worker.py` change |
| Dev user | OIDC (Keycloak) | `api/deps.py::get_current_user` |

## Open decisions

- **Unit conversion across substances** (mg/dL ↔ mmol/L) needs molar masses and is never
  assumed: such pairs are reported as different.
- **Several rules per field are paired automatically** (closest pair first). If a
  reviewer sees odd pairings on real protocols, pairing by timepoint first is the next step.
- **Earlier decisions are not carried over on a re-run.** A new run re-checks everything;
  a new ticket links to the previous run's ticket for the same field (`previous_ticket_id`)
  so the reviewer can see what was decided before.
