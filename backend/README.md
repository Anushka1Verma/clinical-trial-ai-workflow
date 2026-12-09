# Concord backend

API and background worker for Concord's clinical trial workflows. Phase 1 is built end to
end: protocol → field spec (the protocol's lab-rule fields, found by the LLM; optional CRF/SAP
templates add and guard; confirmed by a person) → protocol rules (Docling + LLM, verified) →
lab feed rules → field-by-field check → tickets and review → validated dataset.

**The protocol defines the fields.** The CRF and SAP templates are optional: a field they
ask for that the protocol lacks is added and flagged; a protocol field they lack is added
too. Without any template, the protocol alone defines the fields.

## Start here: how to read the docs

Read them in this order:

1. **[docs/walkthrough.md](docs/walkthrough.md)**: the main guide. It follows the data
   through Phase 1 step by step. For each step it gives the file, what goes in and out,
   whether code or the AI does it and why, and every check and conversion. It ends
   with a real run on protocol APD334-302 and answers to the usual questions (why an
   LLM, latency, why not a chatbot).
2. **[docs/architecture.md](docs/architecture.md)**: how the API, worker, job queue,
   database, events and LLM fit together, plus every endpoint.
3. **[docs/phase1.md](docs/phase1.md)**: the Phase 1 states, steps and dataset format.
4. **[docs/lab-feed-format.md](docs/lab-feed-format.md)**: the lab feed CSV columns.
5. **[docs/reference.md](docs/reference.md)**: every module, class and function with its
   parameters and docstring, generated from the code by `scripts/gen_reference.py`.
   The function bodies have step-by-step comments.
6. **[docs/runs/apd334-302/](docs/runs/apd334-302/)**: the reports from five real runs
   (runs 1-3: before and after the extraction fixes; run 4: protocol + templates; run 5:
   protocol only) and the validated dataset.

## Run it (Windows, PowerShell)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev,docling]"
Copy-Item .env.example .env
alembic upgrade head
```

Choose the LLM in `.env` (see `.env.example`): either Ollama Cloud with
`OLLAMA_API_KEY=...`, or a local Ollama (`CONCORD_LLM_BASE_URL=http://localhost:11434`,
`CONCORD_LLM_MODEL=qwen3:8b`, `CONCORD_LLM_ENFORCE_SCHEMA=true`,
`CONCORD_LLM_NUM_CTX=12288`). Then check the LLM connection:

```powershell
python -m concord.llm
```

Then, in two terminals:

```powershell
uvicorn concord.api.main:app --reload
```

```powershell
python -m concord.worker
```

API docs: http://localhost:8000/docs

## Run Phase 1 on a real protocol

`samples/apd334-302/` has a synthetic lab feed, optional CRF and SAP templates, and the
reviewed field spec for protocol APD334-302 (`scripts/make_samples.py` rebuilds them). The
protocol PDF is not in the repo: it is posted on ClinicalTrials.gov (NCT03996369).

```powershell
python scripts/run_phase1.py --protocol C:/path/to/Prot_000.pdf --local --resolve-demo
```

This drives the real API and worker on a fresh database and writes
`runs/apd334-302/report.md`. Add `--no-templates` to upload only the protocol and lab
feed (the protocol alone defines the fields), with `--out runs/apd334-302-protocol-only`
to keep both reports.

## Tests and lint

The tests use a fake LLM and a fake PDF parser, so they need no network or credits.

```powershell
pytest
ruff check src tests scripts
```

After changing code, regenerate the function reference:

```powershell
python scripts/gen_reference.py
```

## Layout

```
src/concord/
  contracts.py        shared vocabulary: stages, Rule, FieldSpec, jobs, events
  models.py           database tables
  schemas.py          HTTP request/response bodies
  llm.py              the only code that calls the LLM (Ollama API); `python -m concord.llm`
  queue.py            database-backed job queue
  worker.py           background worker (python -m concord.worker)
  events.py           audit events + notifications
  storage.py          file storage
  api/                FastAPI app and routes
  pipeline/
    discovery.py      protocol passages -> the protocol's fields        (code filter + LLM + checks)
    templates.py      optional .docx templates -> numbered items       (code)
    field_spec.py     template fields (LLM); combine protocol + templates (code)
    spec_store.py     save / reuse / confirm the field spec
    protocol.py       protocol PDF -> JSON -> passages                 (Docling)
    search.py         rank passages for a field                        (BM25 + optional embeddings)
    extraction.py     passages -> verified rules per field             (LLM copies + code checks)
    normalize.py      inclusion -> excluding form, units, ALT/AST pairs (code)
    lab_feed.py       lab feed CSV -> rules                            (code)
    consistency.py    compare rules field by field                     (code)
    handlers.py       the three Phase 1 jobs; the protocol parsed once
    review.py         resolve / bypass tickets
    dataset.py        the validated dataset (Phase 1 output)
    runs.py           start and re-run Phase 1
    stages.py         stage rules; the only place stages change
alembic/              database migrations
scripts/              gen_reference.py, make_samples.py, run_phase1.py
samples/              synthetic study inputs for APD334-302
docs/                 the guides listed above
tests/                fakes.py has the sample passages, templates and lab feeds
```

## Adding a database change

```powershell
alembic revision --autogenerate -m "describe the change"
alembic upgrade head
```
