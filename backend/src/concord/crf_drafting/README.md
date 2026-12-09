# CRF drafting

Round 2 adds two standalone drafting commands. Both start from Concord's reviewed Phase 1 dataset. The API and background worker do not run either command yet.

## Qwen reference-based draft

1. [examples.py](examples.py) holds ten structural summaries of public, blank CRFs with links to the originals. The generator includes all ten in every request. This is a reference library stored in the code.
2. [generate.py](generate.py) sends the reviewed field keys, labels, and rule timepoints to Qwen through Concord's Ollama adapter. If supplied, a blank Word template contributes its headings and table headers as layout guidance for that run.
3. Qwen returns section names and the order of field keys in each section. Python checks that every reviewed field appears exactly once, then renders an editable Markdown CRF. Python supplies the field labels, supported units, and review flags from the dataset. Result fields stay blank.

Run from the `backend` directory in an environment with Concord installed and Qwen available on the configured Ollama server:

```powershell
python -m concord.crf_drafting.generate --model qwen3:8b --dataset docs/runs/apd334-302/run3_validated_dataset.json --out out/qwen-crf.md
```

For a company-specific layout, add `--template "C:\path\to\blank-crf.docx"`. The uploaded headings and table headers apply to that draft. The shared reference library stays the same.

## Fixed-template Word control

[__main__.py](__main__.py) fills the screening tables in the APD334-302 Word template. It checks the template's SHA-256 against the reviewed dataset, fills seven sample rows, and flags the two rows that need manual review. The on-treatment sections are for manual completion. The standard control runs without a model. Its optional `--llm-intro` flag drafts a short reviewer cue.

```powershell
python -m concord.crf_drafting --dataset docs/runs/apd334-302/run3_validated_dataset.json --template samples/apd334-302/crf_template.docx --out out/crf-control.docx
```

## Where Pydantic fits

Pydantic is a Python library for defining and validating structured data. In [generate.py](generate.py), `FormLayout` requires at least one section. Each `FormSection` requires a short, non-blank heading and a non-empty list of field keys. Both reject unexpected properties.

[`chat_json()`](../llm.py) includes that schema in the request and validates the model's response against it. A value like `{"sections": []}` fails Pydantic validation. A response with a well-formed but invented field key passes the shape check, then fails the separate dataset check in `propose_layout()`. The Word control's optional reviewer cue also uses Pydantic to validate its returned text.

## Verified so far

The Word control generated a two-page draft. A test client confirmed that the Qwen path sends all ten references, reads optional template structure, renders all 12 sample fields, and rejects a response that drops a field. The live Qwen request still needs a reachable Ollama endpoint. SAP drafting and computation are outside this module.
