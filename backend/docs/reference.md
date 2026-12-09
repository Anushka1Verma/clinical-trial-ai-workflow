# Code reference

Generated from the source by `python scripts/gen_reference.py`; do not edit by hand.
Every function lists its parameters (with types and defaults) and its docstring
(what it does, each parameter, what it returns, what it raises). The function
bodies carry step-by-step comments; open the file to read them.

Modules, in pipeline order:

- `concord/pipeline/templates.py`
- `concord/pipeline/field_spec.py`
- `concord/pipeline/spec_store.py`
- `concord/pipeline/protocol.py`
- `concord/pipeline/search.py`
- `concord/pipeline/extraction.py`
- `concord/pipeline/lab_feed.py`
- `concord/pipeline/consistency.py`
- `concord/pipeline/handlers.py`
- `concord/pipeline/review.py`
- `concord/pipeline/dataset.py`
- `concord/pipeline/runs.py`
- `concord/pipeline/stages.py`
- `concord/llm.py`
- `concord/contracts.py`
- `concord/models.py`
- `concord/queue.py`
- `concord/worker.py`
- `concord/events.py`
- `concord/storage.py`
- `concord/config.py`
- `concord/api/routes/workflows.py`
- `concord/api/routes/files.py`
- `concord/api/routes/field_spec.py`
- `concord/api/routes/tickets.py`

## `concord/pipeline/templates.py`

Read the optional CRF and SAP .docx templates into numbered items the LLM can look at.

No AI here: this walks the Word document in reading order and turns every
paragraph and every table row into a `TemplateItem` that remembers where it
came from (template, heading, table/row). The field spec builder then sends
these items to the LLM and asks which of them ask for a lab rule; those are matched
against the fields found in the protocol (field_spec.combine).

### class `TemplateError`(ValueError)

The file is not a readable .docx template.

### class `TemplateItem`

One piece of a template: a paragraph or a table row.

Attributes:
    id: Number shown to the LLM; unique across both templates.
    source: Which template it came from (crf or sap).
    location: Human-readable place, e.g. "Table 2, row 3".
    heading: The heading path above it, e.g. "6 Safety > 6.2 Laboratory".
    text: The text of the paragraph, or the row's cells joined with " | ".

Fields / values:

- `id: int`
- `source: TemplateSource`
- `location: str`
- `heading: str`
- `text: str`

#### `render`

```python
render(self) -> str
```

The one-line form sent to the LLM: `[id] CRF > heading > location: text`.

### `_blocks` (internal)

```python
_blocks(parent) -> Iterator[Paragraph | Table]
```

Yield paragraphs and tables in document order, including inside content controls.

Args:
    parent: A python-docx Document (or anything with `.element.body`).

Yields:
    Paragraph and Table objects, in the order they appear in the file.

### `_heading_level` (internal)

```python
_heading_level(paragraph: Paragraph) -> int | None
```

The heading level of a paragraph (Title = 0, Heading 1 = 1, ...), or None.

### `_row_text` (internal)

```python
_row_text(cells: list[str]) -> str
```

Join a table row's cells, dropping repeats produced by merged cells.

### `read_docx_template`

```python
read_docx_template(path: Path, source: TemplateSource, start_id: int=1) -> list[TemplateItem]
```

Turn a .docx template into numbered items.

Args:
    path: The .docx file.
    source: Which template this is (crf or sap); stored on every item.
    start_id: The id given to the first item (so ids stay unique across templates).

Returns:
    Items for every non-empty paragraph and table row, in reading order.
    Headings are not items themselves; they become each item's `heading`.

Raises:
    TemplateError: The file cannot be opened as a Word document.

### `read_templates`

```python
read_templates(crf_path: Path | None, sap_path: Path | None) -> list[TemplateItem]
```

Read the templates that were given into one numbered list (CRF first, then SAP).

Args:
    crf_path: The CRF template (.docx), or None when there is none.
    sap_path: The SAP template (.docx), or None when there is none.

Returns:
    All items; ids run on from the CRF into the SAP. Empty when neither is given.

## `concord/pipeline/field_spec.py`

Build the field spec: the lab-rule fields the CRF and SAP will carry.

The PROTOCOL defines the fields. The CRF and SAP templates are optional; when given,
they are an add-on and a guard:

    protocol passages  --discovery.py (LLM + checks)-->  protocol fields   (always)
    template items     --LLM + checks-->                 template fields   (optional)
    combine():
      - a protocol field a template also asks for  -> found_in "both" (template key kept,
        so the form's own field name is used)
      - a protocol field no template asks for      -> found_in "protocol" (added to the
        CRF/SAP: the protocol requires it)
      - a template field the protocol does not state -> found_in "template" (kept, so the
        CRF/SAP still carry it; extraction then finds no protocol rule and opens a
        "missing in protocol" ticket, which a person must decide)
      - on a re-run with a changed protocol, the previously confirmed fields are carried
        over (their keys, labels and descriptions win) so the reviewer only checks
        what is new; a confirmed field the new protocol no longer states is kept too.

A person then reviews and confirms the list (API: /field-spec). A confirmed spec is
reused for every later run and for other workflows with the identical protocol and
templates, identified by `spec_fingerprint`.

### class `DraftField`(BaseModel)

One field as the LLM proposes it (before merging and checking).

Fields / values:

- `key: str`
- `label: str`
- `description: str` = `''`
- `source_template: TemplateSource` = `TemplateSource.CRF`
- `item_ids: list[int]` = `Field(default_factory=list)`
- `parameter: str` = `''`
- `loinc_code: str | None` = `None`
- `search_terms: list[str]` = `Field(default_factory=list)`
- `timepoint: str` = `''`

### class `DraftSpec`(BaseModel)

The LLM's whole answer for one batch of template items.

Fields / values:

- `fields: list[DraftField]`

### `spec_fingerprint`

```python
spec_fingerprint(protocol_sha256: str, crf_sha256: str='', sap_sha256: str='') -> str
```

Identify the inputs a field spec was built from: the protocol and any templates.

Two workflows with the same fingerprint used byte-identical files, so a field spec
confirmed for one can be reused by the other. A missing template counts as "".

Args:
    protocol_sha256: SHA-256 of the protocol PDF.
    crf_sha256: SHA-256 of the CRF template, or "" when none was uploaded.
    sap_sha256: SHA-256 of the SAP template, or "" when none was uploaded.

Returns:
    A 64-character hex digest.

### `slugify`

```python
slugify(text: str) -> str
```

Make a valid field key out of any text ("ALT > 3x ULN" -> "alt_3x_uln").

Args:
    text: Any label or key-like string.

Returns:
    Lowercase letters, digits and underscores, starting with a letter, max 128 chars.

### `_batches` (internal)

```python
_batches(items: list[TemplateItem], size: int) -> list[list[TemplateItem]]
```

Split items into consecutive groups of at most `size`.

### `_merge` (internal)

```python
_merge(drafts: list[DraftField], items_by_id: dict[int, TemplateItem]) -> list[FieldSpec]
```

Combine drafts from all batches into a clean, de-duplicated field spec.

- Drafts whose item_ids point at no real item are dropped (the LLM made them up).
- Drafts with the same key are merged: item ids and search terms are combined,
  and a field seen in both templates becomes source "both".
- The template location is built from the real items, not from the LLM's words.

Args:
    drafts: Every DraftField from every batch, in order.
    items_by_id: Template items by id, to check and describe item_ids.

Returns:
    FieldSpec objects in the order their keys first appeared.

### `template_fields`

```python
template_fields(items: list[TemplateItem], llm: LLM, batch_size: int=60) -> list[FieldSpec]
```

Ask the LLM which template items ask for a lab rule (the optional add-on).

Args:
    items: All items from both templates (templates.read_templates).
    llm: The language model client.
    batch_size: Items per LLM call; long templates take several calls.

Returns:
    The fields the templates ask for (found_in "template"; combine() decides which
    of them the protocol also states).

Raises:
    LLMError: The LLM could not be reached or kept returning invalid JSON.

### `_test_words` (internal)

```python
_test_words(f: FieldSpec) -> set[str]
```

The words naming the field's lab test (its parameter, else its label).

### `_all_words` (internal)

```python
_all_words(f: FieldSpec) -> set[str]
```

Every word that describes the field.

### `_timepoint` (internal)

```python
_timepoint(f: FieldSpec) -> str
```

_(no docstring)_

### `same_field`

```python
same_field(a: FieldSpec, b: FieldSpec) -> int
```

How strongly two fields from different sources are the same field (0 = not).

Same field when one's lab test words all appear among the other's words
("Platelet count" and a template row "Platelets (x10^9/L)") and the timepoints
agree (an empty timepoint agrees with any; "screening" and "any" do not, since an
eligibility limit and an on-treatment rule are different fields).

Returns:
    The number of shared test words (higher = better match), or 0.

### `_pair` (internal)

```python
_pair(left: list[FieldSpec], right: list[FieldSpec]) -> dict[int, int]
```

Pair each right field with at most one left field, best matches first.

Returns:
    {index in right: index in left}.

### `_unique_keys` (internal)

```python
_unique_keys(specs: list[FieldSpec]) -> list[FieldSpec]
```

Give every field a different key (adds _2, _3 when two fields share one).

### `combine`

```python
combine(protocol: list[FieldSpec], templates: list[FieldSpec] | None=None, previous: list[FieldSpec] | None=None) -> tuple[list[FieldSpec], int]
```

Make the field spec: the protocol's fields, checked and extended by the templates.

Args:
    protocol: Fields found in the protocol (discovery.discover_fields).
    templates: Fields the CRF/SAP templates ask for, or None when no template was
        uploaded (then the spec is exactly the protocol's fields).
    previous: The last confirmed spec of this workflow (a re-run after the protocol
        changed), or None.

Returns:
    (the fields in order: protocol fields first, then template-only ones, then
    confirmed fields the new protocol no longer states; how many were carried over
    from `previous`).

## `concord/pipeline/spec_store.py`

Save, load, reuse and confirm a workflow's field spec (database side of field_spec.py).

### `to_spec`

```python
to_spec(row: FieldDefinition) -> FieldSpec
```

A stored field definition as a FieldSpec.

### `load_spec`

```python
load_spec(wf: Workflow) -> list[FieldSpec]
```

The workflow's current field spec, in review order.

### `save_spec`

```python
save_spec(session: Session, wf: Workflow, specs: list[FieldSpec], origin: str) -> None
```

Replace the workflow's field spec.

Args:
    session: Open session (caller commits).
    wf: The workflow.
    specs: The new list; keys must be unique.
    origin: "llm" (drafted), "edited" (changed by a person) or "reused" (copied).

Raises:
    Invalid: Two fields share a key.

### `find_confirmed`

```python
find_confirmed(session: Session, fingerprint: str, exclude_id: int) -> Workflow | None
```

Another workflow whose spec for the same inputs was confirmed by a person.

Args:
    session: Open session.
    fingerprint: field_spec.spec_fingerprint of the protocol (+ templates, if any).
    exclude_id: The asking workflow (not a candidate for itself).

Returns:
    The most recently confirmed such workflow, or None.

### `proceed_to_extraction`

```python
proceed_to_extraction(session: Session, wf: Workflow, *, detail: str, actor_id: int | None=None) -> None
```

Move from FIELD_SPEC to EXTRACTION and queue the extraction job.

### `confirm_spec`

```python
confirm_spec(session: Session, wf: Workflow, user_id: int) -> None
```

A person confirms the drafted field spec; extraction starts.

Args:
    session: Open session (caller commits).
    wf: The workflow; must be at FIELD_SPEC / NEEDS_REVIEW.
    user_id: The reviewer (recorded in the audit trail).

Raises:
    Conflict: The workflow is not waiting for spec confirmation.
    Invalid: The spec is empty.

## `concord/pipeline/protocol.py`

Protocol PDF -> structured JSON -> passages.

Docling converts the PDF into a structured document (sections, paragraphs, tables,
each with its page number). That document is saved as JSON for the audit trail,
and also cut into `Passage`s: section-sized pieces of text that search.py can rank
and extraction.py can show to the LLM.

Docling is an optional install (it pulls PyTorch): `pip install -e ".[docling]"`.
Tests use a fake parser through `set_parser()`.

### class `ProtocolParseError`(RuntimeError)

The protocol PDF could not be converted.

### class `Passage`

A piece of the protocol shown to the LLM as one unit.

Attributes:
    id: Number used in prompts and evidence ("passage 12").
    text: The passage text (tables are flattened to text by Docling).
    section: The heading path, e.g. "6 Safety > 6.2 Hepatic toxicity".
    pages: The PDF page numbers the text comes from (1-based).

Fields / values:

- `id: int`
- `text: str`
- `section: str` = `''`
- `pages: list[int]` = `field(default_factory=list)`

#### `render`

```python
render(self) -> str
```

How the passage appears in an LLM prompt.

### class `ParsedProtocol`

The result of parsing a protocol PDF.

Attributes:
    document: The full structured document as JSON-ready data (saved as an artifact).
    passages: The document cut into passages, in reading order.

Fields / values:

- `document: dict[str, Any]`
- `passages: list[Passage]`

### class `ProtocolParser`(Protocol)

Anything that can turn a protocol PDF into a ParsedProtocol.

#### `parse`

```python
parse(self, path: Path) -> ParsedProtocol
```

Parse the PDF at `path`.

### `merge_chunks`

```python
merge_chunks(chunks: list[tuple[str, str, list[int]]], max_chars: int) -> list[Passage]
```

Join small consecutive chunks of the same section, and split very long ones.

Docling's chunker yields one chunk per paragraph/table, which is too small to
carry context (a threshold sentence often sits next to its action sentence).

Args:
    chunks: (text, section, pages) per chunk, in reading order.
    max_chars: Target maximum passage length.

Returns:
    Passages numbered from 1.

### class `DoclingParser`

Protocol parser built on Docling (layout analysis + table structure).

Args:
    ocr: Run OCR on page images; needed for scanned PDFs, slower otherwise.
    max_chars: Target maximum passage length.

#### `__init__`

```python
__init__(self, ocr: bool=False, max_chars: int=2000)
```

_(no docstring)_

#### `parse`

```python
parse(self, path: Path) -> ParsedProtocol
```

Convert the PDF and cut it into passages.

Args:
    path: The protocol PDF.

Returns:
    The Docling document as a dict, and its passages.

Raises:
    ProtocolParseError: Docling is missing or the PDF could not be converted.

### `get_parser`

```python
get_parser() -> ProtocolParser
```

The protocol parser used by the worker (Docling, configured from settings).

### `set_parser`

```python
set_parser(parser: ProtocolParser | None) -> None
```

Replace the parser (tests pass a fake; None rebuilds from settings next time).

## `concord/pipeline/search.py`

Find the protocol passages most relevant to a field.

Two rankings are combined with reciprocal rank fusion (RRF):
- keyword search (BM25): good at exact terms such as "ALT", "ULN", "Grade 3";
- search by meaning (embeddings, optional): finds "liver function abnormalities"
  for a field about ALT even without shared words.
Without an embedding model only BM25 is used.

### `tokenize`

```python
tokenize(text: str) -> list[str]
```

Lowercase word/number tokens for BM25 ("ALT > 3.0 x ULN" -> ["alt","3.0","x","uln"]).

### `_cosine` (internal)

```python
_cosine(a: list[float], b: list[float]) -> float
```

Cosine similarity of two vectors (0 when either is all zeros).

### `searchable`

```python
searchable(passages: list[Passage], exclude_sections: list[str]) -> list[Passage]
```

Drop passages from sections that must never supply rules.

Args:
    passages: All protocol passages.
    exclude_sections: Lowercase substrings of section headings to drop, e.g.
        "summary of changes" (an amendment's history quotes superseded limits).

Returns:
    The passages to search, in their original order (ids unchanged).

### class `PassageIndex`

A searchable index over one protocol's passages.

Args:
    passages: The protocol passages.
    llm: Used for embeddings when an embedding model is configured; None or an
        LLM whose `embed` returns None means keyword search only.

#### `__init__`

```python
__init__(self, passages: list[Passage], llm: LLM | None=None)
```

_(no docstring)_

#### `search`

```python
search(self, query: str, k: int=5) -> list[Passage]
```

The `k` passages most relevant to `query`, best first.

Args:
    query: Field label, parameter and search terms joined together.
    k: How many passages to return.

Returns:
    Up to k passages.

## `concord/pipeline/extraction.py`

Pull each field's rules out of the protocol with the LLM, and check the LLM's work.

For every field in the confirmed spec:
    1. search.py picks the top-k protocol passages for the field;
    2. the LLM fills in Rule objects from those passages only, each with the passage
       id and an exact quote;
    3. code verifies every rule: the cited passage was one it was shown, the quote
       really is in that passage, and the threshold number appears in the quote.
Rules that fail verification are kept (so a reviewer can see them) but marked
unverified and never used for matching.

### class `RuleDraft`(Rule)

A rule as the LLM returns it: a Rule plus where it says it found it.

`criterion` says whether the quote is an inclusion or exclusion criterion; code
(normalize.py) uses it to put eligibility rules in their excluding form.

Fields / values:

- `passage_id: int`
- `quote: str` = `Field(min_length=1)`
- `criterion: Literal['inclusion', 'exclusion', 'other']` = `'other'`

### class `ExtractionAnswer`(BaseModel)

The LLM's answer for one field.

Fields / values:

- `rules: list[RuleDraft]`

### class `FoundRule`

A protocol rule after verification, ready to be stored.

Attributes:
    field_key: The field it belongs to.
    rule: The rule itself (no passage/quote).
    evidence: {"passage_id", "page", "pages", "section", "quote"}.
    verified: True when the quote and threshold check out.
    note: Why it is unverified ("" when verified).

Fields / values:

- `field_key: str`
- `rule: Rule`
- `evidence: dict[str, Any]` = `field(default_factory=dict)`
- `verified: bool` = `True`
- `note: str` = `''`

### `normalize_text`

```python
normalize_text(text: str) -> str
```

Normalize text for comparison: unicode forms, symbols, case and whitespace.

Args:
    text: Any text.

Returns:
    Lowercase text with "×"->"x", "≤"->"<=", dashes unified and runs of whitespace
    collapsed, so a PDF's "≤ 3 × ULN" equals a typed "<= 3 x ULN".

### `quote_in_passage`

```python
quote_in_passage(quote: str, passage_text: str, min_score: float=92.0) -> bool
```

Is the quote really in the passage?

Exact (normalized) substring first; otherwise a fuzzy partial match tolerates
small PDF artefacts (hyphenation, ligatures, a dropped space).

Args:
    quote: The quote the LLM returned.
    passage_text: The passage it claims to quote.
    min_score: RapidFuzz partial_ratio needed for a fuzzy match (0-100).

Returns:
    True when the quote is found.

### `numbers_in`

```python
numbers_in(text: str) -> set[float]
```

All numbers written in a text ("1,500 or 2.5 x ULN" -> {1500.0, 2.5}).

### `threshold_in_quote`

```python
threshold_in_quote(rule: Rule, quote: str) -> bool
```

Does the quote actually contain the rule's threshold number(s)?

Catches the LLM quoting the right sentence but writing a different number.

Args:
    rule: The extracted rule.
    quote: Its quote.

Returns:
    True when threshold (and threshold_high, if any) appear in the quote.

### `build_query`

```python
build_query(spec: FieldSpec) -> str
```

The search query for a field: label, parameter, description and search terms.

### `verify`

```python
verify(draft: RuleDraft, field_key: str, shown: dict[int, Passage]) -> list[FoundRule]
```

Check one LLM draft (passage, quote, threshold), then normalize it.

Args:
    draft: The rule the LLM returned.
    field_key: The field being extracted.
    shown: The passages the LLM was shown, by id.

Returns:
    Usually one FoundRule; two when the quote covers a pair of parameters
    ("ALT or AST > 8 x ULN"). When a check fails, one FoundRule with
    `verified` False, a `note` saying why, and the rule exactly as the LLM gave it.

### `dedupe`

```python
dedupe(found: list[FoundRule]) -> list[FoundRule]
```

Keep each distinct rule once (a synopsis repeats the eligibility criteria).

A verified rule wins over an unverified copy of the same rule. The pages of the
copies are kept in the evidence as "also_on_pages".

Args:
    found: One field's rules, in the order found.

Returns:
    The rules without duplicates, in first-seen order.

### `extract_field`

```python
extract_field(spec: FieldSpec, index: PassageIndex, llm: LLM, top_k: int=5) -> list[FoundRule]
```

Extract and verify the rules for one field.

Args:
    spec: The field to fill.
    index: Search index over the protocol passages.
    llm: The language model client.
    top_k: How many passages to show the LLM.

Returns:
    Verified and unverified rules for this field (empty when none were found).

### `extract_protocol_rules`

```python
extract_protocol_rules(specs: list[FieldSpec], index: PassageIndex, llm: LLM, top_k: int=5) -> list[FoundRule]
```

Extract rules for every field of the spec (one LLM call per field).

Args:
    specs: The confirmed field spec.
    index: Search index over the protocol passages.
    llm: The language model client.
    top_k: Passages per field.

Returns:
    All found rules, in spec order.

## `concord/pipeline/lab_feed.py`

Read the lab feed CSV: one rule per row, in the same shape as a protocol rule.

No AI here. The CSV format is ours (docs/lab-feed-format.md), so every row maps
straight onto `contracts.Rule`. Bad rows are reported with their line number; the
upload endpoint rejects a file with any bad row, so the worker only sees clean files.

### class `LabFeedError`(ValueError)

The lab feed CSV has problems. `errors` lists them, one per line.

#### `__init__`

```python
__init__(self, errors: list[str])
```

_(no docstring)_

### class `LabRow`

One valid lab feed row.

Attributes:
    line: The CSV line number (header is line 1), shown as evidence.
    field_key: Which field of the spec the rule belongs to.
    rule: The rule.

Fields / values:

- `line: int`
- `field_key: str`
- `rule: Rule`

### class `LabFeed`

A parsed lab feed: the valid rows and a message for every bad one.

Fields / values:

- `rows: list[LabRow]` = `field(default_factory=list)`
- `errors: list[str]` = `field(default_factory=list)`

### `_clean_cell` (internal)

```python
_clean_cell(value: str) -> str | None
```

Trim a cell; empty becomes None.

### `_normalize_row` (internal)

```python
_normalize_row(raw: dict[str, str | None]) -> dict[str, str | None]
```

Accept common spellings: "≥" for ">=", "XULN" for "xULN", "Interrupt_Dosing" etc.

Args:
    raw: Cell values by column name (already trimmed).

Returns:
    The same row with comparator, threshold_basis and action normalized.

### `_format_error` (internal)

```python
_format_error(line: int, exc: ValidationError) -> str
```

One readable message for a row's validation errors: 'Line 4: threshold: ...'.

### `read_lab_feed`

```python
read_lab_feed(path: Path) -> LabFeed
```

Read and validate a lab feed CSV.

Args:
    path: The CSV file (UTF-8, with or without BOM; comma-separated).

Returns:
    The valid rows and an error message per problem. A missing required column
    makes every row invalid, so it is reported once and no rows are returned.

### `check_lab_feed`

```python
check_lab_feed(path: Path) -> LabFeed
```

Read a lab feed and raise if anything is wrong (used at upload and by the worker).

Args:
    path: The CSV file.

Returns:
    The parsed feed, when it has no errors.

Raises:
    LabFeedError: With every problem found.

### `template_csv`

```python
template_csv(specs: list[FieldSpec] | None=None) -> str
```

A lab feed CSV to fill in: the header plus example rows.

Args:
    specs: When given (a confirmed field spec), one starter row per field with
        its key and parameter filled in; otherwise two illustrative examples.

Returns:
    CSV text.

## `concord/pipeline/consistency.py`

Compare protocol rules with lab-feed rules, field by field. Pure functions, no database.

A field is consistent only when both sources hold the same set of rules and every
part of every rule is the same: parameter, comparator, threshold(s), basis, unit,
timepoint, action and action detail. Numbers are compared as numbers and absolute
thresholds in different but convertible units are converted (10 g/dL == 100 g/L).
No AI is used here, so every decision can be explained and repeated.

### `normalize_unit`

```python
normalize_unit(unit: str | None) -> str
```

A canonical spelling for comparing unit strings.

Args:
    unit: e.g. " x10^9 /L", "µmol/L", "IU/L".

Returns:
    e.g. "10^9/l"-style text: spaces removed, micro sign -> "u", "IU" -> "U",
    "**" -> "^", a leading "x" before a power of ten removed. "" for None.

### `to_quantity`

```python
to_quantity(value: float, unit: str | None) -> pint.Quantity | None
```

Turn a number and a unit string into a pint quantity, or None if pint can't read it.

Handles a power-of-ten prefix that pint cannot parse itself ("10^9/L" means
10^9 per litre).

Args:
    value: The number.
    unit: The unit as written.

Returns:
    A pint Quantity, or None.

### `same_number`

```python
same_number(a: float | None, b: float | None) -> bool
```

Equal numbers, allowing for float rounding (3 == 3.0, 0.1+0.2 == 0.3).

### `same_amount`

```python
same_amount(a: float | None, a_unit: str | None, b: float | None, b_unit: str | None) -> bool
```

Do two amounts mean the same quantity? (10 g/dL vs 100 g/L -> True)

Args:
    a, a_unit: Protocol number and unit.
    b, b_unit: Lab feed number and unit.

Returns:
    True when the units are spelled the same and the numbers are equal, or when
    both convert to the same quantity. False otherwise (including unreadable units).

### `_timepoint` (internal)

```python
_timepoint(t: str) -> str
```

Canonical timepoint: "Cycle 1 Day 1" -> "cycle_1_day_1".

### class `Outcome`(StrEnum)

_(no docstring)_

Fields / values:

- `MATCH = 'match'`
- `RULE_MISMATCH = TicketReason.RULE_MISMATCH.value`
- `MISSING_IN_PROTOCOL = TicketReason.MISSING_IN_PROTOCOL.value`
- `MISSING_IN_LAB_FEED = TicketReason.MISSING_IN_LAB_FEED.value`
- `MISSING_IN_BOTH = TicketReason.MISSING_IN_BOTH.value`

### class `Difference`

One way the two sources disagree.

Attributes:
    pair: Which rule pair (0-based) it is about; None for a whole-field difference.
    part: The rule part ("threshold", "action", ...) or "rule" when a rule exists
        in only one source.
    protocol: The protocol's value, as display text (None when absent).
    lab: The lab feed's value, as display text (None when absent).

Fields / values:

- `pair: int | None`
- `part: str`
- `protocol: str | None`
- `lab: str | None`

#### `to_dict`

```python
to_dict(self) -> dict[str, Any]
```

JSON-ready form stored on the ticket.

### class `FieldComparison`

The result of comparing one field.

Attributes:
    field_key: The field.
    outcome: MATCH, or the ticket reason.
    pairs: (protocol index, lab index) pairs, either side None when unpaired.
    differences: Everything that differs (empty on MATCH).

Fields / values:

- `field_key: str`
- `outcome: Outcome`
- `pairs: list[tuple[int | None, int | None]]` = `field(default_factory=list)`
- `differences: list[Difference]` = `field(default_factory=list)`

### `describe`

```python
describe(rule: Rule) -> str
```

A rule as one line of text, e.g. "ALT > 3 xULN (any) -> interrupt_dosing".

### `_amount_text` (internal)

```python
_amount_text(rule: Rule) -> str
```

Threshold for display: "3 xULN", "100 10^9/L", "2-5 mg/dL".

### `compare_rules`

```python
compare_rules(p: Rule, lab: Rule) -> list[tuple[str, str | None, str | None]]
```

Compare two rules part by part.

Args:
    p: The protocol rule.
    lab: The lab feed rule.

Returns:
    (part, protocol text, lab text) for every part that differs; empty when equal.

### `pair_rules`

```python
pair_rules(protocol: list[Rule], lab: list[Rule]) -> list[tuple[int | None, int | None]]
```

Pair each protocol rule with the lab rule it is most likely meant to equal.

Greedy: repeatedly take the closest remaining pair (fewest differing parts);
whatever is left over is unpaired. Fields rarely have more than a few rules.

Args:
    protocol: The field's protocol rules.
    lab: The field's lab feed rules.

Returns:
    Pairs of indexes, protocol order first, then unpaired lab rules.

### `compare_field`

```python
compare_field(field_key: str, protocol: list[Rule], lab: list[Rule]) -> FieldComparison
```

Decide whether a field is consistent, and if not, exactly how.

Args:
    field_key: The field.
    protocol: Its verified protocol rules.
    lab: Its lab feed rules.

Returns:
    A FieldComparison: MATCH, or a ticket reason with the differences.

## `concord/pipeline/handlers.py`

Phase 1 job handlers. Each runs inside one database transaction in the worker.

    phase1.build_field_spec  -> protocol parsed; fields found in it (+ optional templates)
                                -> FIELD_SPEC needs_review (a person confirms)
                                or straight to EXTRACTION when a confirmed spec exists
    phase1.extract           -> protocol rules + lab feed rules stored, then CONSISTENCY_CHECK
    phase1.check_consistency -> tickets (needs_review), or the validated dataset

If a handler raises, its whole transaction rolls back and the job is retried, so
handlers never leave half-written results. Each handler first checks the workflow
is still at its stage; a job for a workflow that moved on is skipped.

### `_workflow_at` (internal)

```python
_workflow_at(session: Session, workflow_id: int, stage: Stage) -> Workflow | None
```

Load the workflow if it is still at `stage` and running; None means skip the job.

Args:
    session: Open session.
    workflow_id: From the job payload.
    stage: The stage this job type works on.

Returns:
    The workflow, or None when it was deleted or has moved on (a stale job).

### `_path` (internal)

```python
_path(wf: Workflow, kind: FileKind)
```

Local path of one of the workflow's uploaded files.

### `protocol_passages`

```python
protocol_passages(session: Session, wf: Workflow) -> list[Passage]
```

The protocol's passages: parsed once per protocol file, then reused.

Docling takes minutes on a long protocol, and both the field spec and the
extraction need the passages, so the first stage that needs them parses the PDF
and saves two artifacts: the structured JSON (for the audit trail) and the passages
(tagged with the PDF's SHA-256). Later stages and re-runs with the same PDF read the
saved passages; a new protocol upload is parsed again.

Args:
    session: Open session (caller commits).
    wf: The workflow.

Returns:
    The passages in reading order.

### `_template_paths` (internal)

```python
_template_paths(wf: Workflow)
```

Local paths of the CRF and SAP templates; None for one that was not uploaded.

### `handle_build_field_spec`

```python
handle_build_field_spec(session: Session, payload: WorkflowJob) -> None
```

Get the field spec: reuse a confirmed one, or find the fields in the protocol.

Order of preference:
  1. This workflow's own confirmed spec, if the protocol and templates have not
     changed (a re-run after a lab feed fix) -> straight to extraction.
  2. A spec confirmed by another workflow with the identical protocol and
     templates -> copied, counted as confirmed, straight to extraction.
  3. Otherwise find the fields in the protocol (discovery.py); if CRF/SAP templates
     were uploaded, match their fields in and add the ones the protocol lacks; on a
     re-run, carry over the previously confirmed fields -> a person reviews it.

Args:
    session: Open session; committed by the worker on success.
    payload: Which workflow.

### `_draft_detail` (internal)

```python
_draft_detail(specs: list, template_only: int, carried: int, *, has_templates: bool) -> str
```

The activity line shown when a drafted field spec waits for review.

### `handle_extract`

```python
handle_extract(session: Session, payload: WorkflowJob) -> None
```

Protocol PDF -> JSON -> rules per field (LLM, verified); lab feed CSV -> rules.

Steps:
  1. Read the lab feed (deterministic; it was validated at upload).
  2. Get the protocol's passages (Docling ran in the field spec step; reused).
  3. Index its passages; for each field, search + LLM extraction + verification.
  4. Store every rule (this run's earlier attempt, if any, is replaced).
  5. Move to the consistency check.

Args:
    session: Open session; committed by the worker on success.
    payload: Which workflow.

### `_entry` (internal)

```python
_entry(row: ExtractedRule) -> dict[str, Any]
```

How an extracted rule is shown on a ticket.

### `handle_check_consistency`

```python
handle_check_consistency(session: Session, payload: WorkflowJob) -> None
```

Compare protocol and lab feed rules field by field; open tickets or finish Phase 1.

For every field of the spec:
  - both sources hold the same rules  -> a MATCHED validated field;
  - anything differs or is missing    -> a ticket listing exactly what differs.
No tickets -> the validated dataset is written and the workflow moves to CRF generation.

Args:
    session: Open session; committed by the worker on success.
    payload: Which workflow.

## `concord/pipeline/review.py`

Manual review: a person resolves or bypasses a ticket.

    use_protocol  -> the field takes the protocol's verified rules
    use_lab_feed  -> the field takes the lab feed's rules
    correct       -> the reviewer enters the rules
    bypass        -> the field is left empty (the CRF leaves it blank)

Every decision needs a reason and is recorded in the audit trail. When the last
open ticket of the run is closed, the validated dataset is written and the workflow
moves to CRF generation. To fix a source file instead, upload the corrected file
and re-run Phase 1 (runs.start_run); open tickets are then superseded.

### `_rules_from` (internal)

```python
_rules_from(entries: list[dict], *, verified_only: bool) -> list[Rule]
```

Rules stored on a ticket side (protocol_rules / lab_rules) as Rule objects.

### `resolve_ticket`

```python
resolve_ticket(session: Session, ticket: Ticket, *, action: ResolutionAction, reason: str, user: User, rules: list[Rule] | None=None) -> Ticket
```

Close a ticket with a reviewer's decision and update the validated field.

Args:
    session: Open session (caller commits).
    ticket: The ticket; must be open and belong to the workflow's current run.
    action: What to do (see module docstring).
    reason: Why; required, recorded in the audit trail.
    user: The reviewer.
    rules: The rules to use; required for `correct`, ignored otherwise.

Returns:
    The updated ticket.

Raises:
    Conflict: The ticket is not open, or the workflow is not waiting for review.
    Invalid: No reason, or the chosen source has no rules, or `correct` without rules.

## `concord/pipeline/dataset.py`

The validated dataset: Phase 1's output and Phase 2's input.

When every field is either matched or resolved by a reviewer, the dataset is
written once as a JSON file (an Artifact, with its SHA-256 in the audit trail)
and the workflow moves on to CRF generation.

### `build_dataset`

```python
build_dataset(session: Session, wf: Workflow) -> dict[str, Any]
```

Assemble the validated dataset for the workflow's current run.

Args:
    session: Open session.
    wf: The workflow.

Returns:
    JSON-ready dict: workflow info, source file hashes, one entry per field of the
    spec (status, source, rules or null when bypassed, evidence, ticket and the
    reviewer's decision), and a summary. Fields without a validated value yet
    appear with status "pending".

### `latest_dataset`

```python
latest_dataset(session: Session, wf: Workflow) -> Artifact | None
```

The most recently written validated dataset of the workflow, if any.

### `save_artifact`

```python
save_artifact(session: Session, wf: Workflow, kind: ArtifactKind, filename: str, data: bytes) -> Artifact
```

Store bytes the pipeline produced and record them as an Artifact.

Args:
    session: Open session (caller commits).
    wf: The workflow.
    kind: What it is.
    filename: Name used for downloads.
    data: The file content.

Returns:
    The new Artifact row (with size and SHA-256).

### `complete_phase1`

```python
complete_phase1(session: Session, wf: Workflow, *, detail: str, actor_id: int | None=None) -> Artifact
```

Write the validated dataset and move the workflow to CRF generation.

Args:
    session: Open session (caller commits).
    wf: The workflow, at CONSISTENCY_CHECK with every field validated.
    detail: Sentence for the activity log / notification.
    actor_id: Who finished it (the last reviewer), or None for the system.

Returns:
    The dataset Artifact.

Raises:
    RuntimeError: Some field has no validated value (a bug: callers check first).

### `open_ticket_count`

```python
open_ticket_count(session: Session, wf: Workflow) -> int
```

Number of open tickets in the workflow's current run.

## `concord/pipeline/runs.py`

Starting Phase 1, and running it again after a source file was replaced.

### `missing_files`

```python
missing_files(wf: Workflow) -> list[FileKind]
```

The required source files not uploaded yet (the protocol and the lab feed).

The CRF and SAP templates are optional, so they are never "missing".

### `supersede_open_tickets`

```python
supersede_open_tickets(session: Session, wf: Workflow, actor_id: int | None) -> list[int]
```

Close the current run's open tickets as SUPERSEDED (a new run will re-check them).

Args:
    session: Open session (caller commits).
    wf: The workflow.
    actor_id: Who started the new run.

Returns:
    The ids of the tickets superseded.

### `_start_detail` (internal)

```python
_start_detail(wf: Workflow) -> str
```

The first run's activity line, saying which optional templates were given.

### `start_run`

```python
start_run(session: Session, wf: Workflow, *, actor_id: int, rerun: bool) -> None
```

Start Phase 1 (first time or again): new run number, then build the field spec.

The field spec job reuses the confirmed spec when the protocol and templates have not
changed (e.g. only the lab feed was fixed), so the re-run goes straight to extraction.
When the protocol changed, the fields are found again and the previously confirmed
ones are carried over, so the reviewer only checks what is new.

Args:
    session: Open session (caller commits).
    wf: The workflow.
    actor_id: The person starting it.
    rerun: False for the first start (from FILES), True for a re-run.

Raises:
    Conflict: The workflow is not in a state that allows this.
    Invalid: Source files are missing.

## `concord/pipeline/stages.py`

Which stage can follow which, and the one function that moves a workflow.

### `can_rerun`

```python
can_rerun(wf: Workflow) -> bool
```

Can Phase 1 be run again for this workflow right now?

Args:
    wf: The workflow.

Returns:
    True when it is in a Phase 1 stage (or waiting at the start of Phase 2) and
    no job is working on it.

### `can_change_files`

```python
can_change_files(wf: Workflow) -> bool
```

Can source files be uploaded or replaced now? (Before the first run, or when re-runnable.)

### `transition`

```python
transition(session: Session, workflow: Workflow, *, stage: Stage, status: WorkflowStatus, detail: str | None=None, actor_id: int | None=None, rerun: bool=False) -> None
```

Move a workflow to a stage/status and record it (event + notification).

Args:
    session: The open database session (the caller commits).
    workflow: The workflow to move.
    stage: The target stage: the current one, or the next one in NEXT_STAGE.
    status: The target status.
    detail: A sentence for the activity log and the notification body.
    actor_id: Who caused it (None = the system).
    rerun: Allow going back to FIELD_SPEC to run Phase 1 again.

Raises:
    Conflict: The move is not allowed.

## `concord/llm.py`

The one place that talks to the LLM server (Ollama: local, cloud, or vLLM later).

Everything else in the pipeline calls `LLM.chat_json(...)` with a Pydantic model
describing the answer it wants, and gets back a validated instance of that model.
Tests replace the client with a fake via `set_llm()`.

### class `LLMError`(RuntimeError)

The LLM could not be reached or never produced a valid answer.

Attributes:
    status_code: The HTTP status from the server when there was one (401 bad key,
        402 no credits, 404 unknown model, 429 rate limited), else None.

#### `__init__`

```python
__init__(self, message: str, status_code: int | None=None)
```

_(no docstring)_

### class `LLM`(Protocol)

What the pipeline needs from a language model.

#### `chat_json`

```python
chat_json(self, system: str, user: str, schema: type[T]) -> T
```

Ask a question and get an answer shaped like `schema`.

#### `embed`

```python
embed(self, texts: list[str]) -> list[list[float]] | None
```

Embedding vectors for `texts`, or None when no embedding model is configured.

### `extract_json`

```python
extract_json(text: str) -> str
```

Pull the JSON object out of a model reply.

Models sometimes wrap JSON in ```json fences or add a sentence before it,
especially when the server cannot enforce the schema (Ollama Cloud).

Args:
    text: The raw reply text.

Returns:
    The substring from the first '{' to the last '}' (fences removed), or the
    stripped text unchanged when it contains no braces.

### `schema_instructions`

```python
schema_instructions(schema: type[BaseModel]) -> str
```

The text appended to every system prompt describing the required JSON.

Args:
    schema: The Pydantic model the answer must match.

Returns:
    Instructions plus the model's JSON Schema, pretty-printed.

### `sends_key`

```python
sends_key(base_url: str) -> bool
```

Whether the API key should be sent to `base_url`.

Args:
    base_url: The configured LLM server address.

Returns:
    True only for https://ollama.com (and its subdomains); a local server
    such as http://localhost:11434 never receives the cloud key.

### class `OllamaLLM`

LLM client for any server that speaks the Ollama API.

Args:
    settings: Where to connect (llm_base_url), which model, the API key, and
        behaviour switches (llm_enforce_schema, llm_think, llm_max_retries).
    client: An `ollama.Client` to use instead of building one (tests).

#### `__init__`

```python
__init__(self, settings: Settings, client: Client | None=None)
```

_(no docstring)_

#### `chat_json`

```python
chat_json(self, system: str, user: str, schema: type[T]) -> T
```

Ask the model and validate its reply against `schema`, retrying if it is invalid.

Args:
    system: The system prompt (role, rules). The JSON Schema is appended to it.
    user: The user message (the material to work on).
    schema: Pydantic model the reply must validate against.

Returns:
    The validated reply.

Raises:
    LLMError: The server returned an HTTP error, or every attempt produced
        JSON that did not match the schema.

#### `embed`

```python
embed(self, texts: list[str]) -> list[list[float]] | None
```

Embed texts with `embed_model`, or return None when it is not configured.

Args:
    texts: The strings to embed (passages or a query).

Returns:
    One vector per text, or None (callers then use keyword search only).

Raises:
    LLMError: The server rejected the request.

### `get_llm`

```python
get_llm() -> LLM
```

The LLM client used by the worker (built from settings on first use).

### `set_llm`

```python
set_llm(llm: LLM | None) -> None
```

Replace the LLM client (tests pass a fake; None rebuilds from settings next time).

### class `_Ping`(BaseModel)

_(no docstring)_

Fields / values:

- `reply: str`

### `main`

```python
main() -> None
```

Connection check: `python -m concord.llm` sends one request and prints the reply.

## `concord/contracts.py`

Shared vocabulary between the API, the worker and the frontend.

Everything that crosses a process boundary is defined here: workflow stages and
statuses, the shape of a lab rule and a field spec, job types and their payloads,
and event types and their payloads. Change these deliberately; the frontend and
stored rows depend on the values.

### class `Stage`(StrEnum)

_(no docstring)_

Fields / values:

- `FILES = 'files'`
- `FIELD_SPEC = 'field_spec'`
- `EXTRACTION = 'extraction'`
- `CONSISTENCY_CHECK = 'consistency_check'`
- `CRF_GENERATION = 'crf_generation'`
- `SAP_COMPUTATION = 'sap_computation'`
- `COMPLETE = 'complete'`

### class `WorkflowStatus`(StrEnum)

_(no docstring)_

Fields / values:

- `DRAFT = 'draft'`
- `RUNNING = 'running'`
- `NEEDS_REVIEW = 'needs_review'`
- `WAITING = 'waiting'`
- `FAILED = 'failed'`
- `COMPLETE = 'complete'`

### class `FileKind`(StrEnum)

_(no docstring)_

Fields / values:

- `CRF_TEMPLATE = 'crf_template'`
- `SAP_TEMPLATE = 'sap_template'`
- `PROTOCOL = 'protocol'`
- `LAB_FEED = 'lab_feed'`

### class `ArtifactKind`(StrEnum)

Files the pipeline produces (as opposed to files people upload).

Fields / values:

- `PROTOCOL_JSON = 'protocol_json'`
- `PROTOCOL_PASSAGES = 'protocol_passages'`
- `VALIDATED_DATASET = 'validated_dataset'`

### class `Comparator`(StrEnum)

_(no docstring)_

Fields / values:

- `GT = '>'`
- `GE = '>='`
- `LT = '<'`
- `LE = '<='`
- `EQ = '='`
- `BETWEEN = 'between'`

### class `ThresholdBasis`(StrEnum)

_(no docstring)_

Fields / values:

- `ABSOLUTE = 'absolute'`
- `X_ULN = 'xULN'`
- `X_LLN = 'xLLN'`
- `X_BASELINE = 'xBaseline'`

### class `RuleAction`(StrEnum)

What the protocol says to do when the condition is met (the adaptation policy).

Fields / values:

- `EXCLUDE = 'exclude'`
- `INTERRUPT_DOSING = 'interrupt_dosing'`
- `REDUCE_DOSE = 'reduce_dose'`
- `DISCONTINUE = 'discontinue'`
- `REPEAT_TEST = 'repeat_test'`
- `MONITOR = 'monitor'`

### class `Rule`(BaseModel)

A lab rule: "if <parameter> <comparator> <threshold> at <timepoint>, then <action>".

Fields / values:

- `parameter: str` = `Field(min_length=1, description='Lab test name, e.g. ALT.')`
- `loinc_code: str | None` = `Field(default=None, description='LOINC code, e.g. 1742-6.')`
- `comparator: Comparator`
- `threshold: float`
- `threshold_high: float | None` = `Field(default=None, description="Upper end for 'between'.")`
- `threshold_basis: ThresholdBasis`
- `unit: str | None` = `Field(default=None, description='Unit of an absolute threshold.')`
- `timepoint: str` = `Field(default='any', description='e.g. screening, cycle1_day1, any.')`
- `action: RuleAction`
- `action_detail: str` = `Field(default='', description='Free-text detail of the action.')`

### class `TemplateSource`(StrEnum)

Which template asks for a field.

Fields / values:

- `CRF = 'crf'`
- `SAP = 'sap'`
- `BOTH = 'both'`

### class `FieldOrigin`(StrEnum)

Where a field of the spec was found.

Fields / values:

- `PROTOCOL = 'protocol'`
- `TEMPLATE = 'template'`
- `BOTH = 'both'`

### class `FieldSpec`(BaseModel)

One field the CRF and SAP will carry: a lab rule, defined by the protocol.

The protocol defines the fields. The optional CRF/SAP templates add fields the
protocol does not state and mark which protocol fields they ask for.
The `key` is the join key everywhere: the lab feed CSV's `field_key` column,
extracted rules, tickets and the validated dataset.

Fields / values:

- `key: str` = `Field(description='snake_case id, e.g. alt_hepatotoxicity_stop.')`
- `label: str` = `Field(min_length=1, max_length=255)`
- `description: str` = `''`
- `found_in: FieldOrigin` = `Field(default=FieldOrigin.PROTOCOL, description='protocol, template or both.')`
- `protocol_location: str` = `Field(default='', description='Where the protocol states it, e.g. "p. 31, 4.1 Inclusion".')`
- `source_template: TemplateSource | None` = `Field(default=None, description='Which template asks for it; None when none does.')`
- `template_location: str` = `Field(default='', description='Where in the template(s) it is.')`
- `parameter: str` = `Field(default='', description='Lab test name, e.g. ALT.')`
- `loinc_code: str | None` = `None`
- `search_terms: list[str]` = `Field(default_factory=list, description='Words to find it with.')`
- `timepoint: str` = `Field(default='', description='When the rule applies: "screening" for eligibility limits, "any" for rules during treatment, "" when not stated (rules of any timepoint fit).')`

### class `TicketStatus`(StrEnum)

_(no docstring)_

Fields / values:

- `OPEN = 'open'`
- `RESOLVED = 'resolved'`
- `BYPASSED = 'bypassed'`
- `SUPERSEDED = 'superseded'`

### class `TicketReason`(StrEnum)

_(no docstring)_

Fields / values:

- `RULE_MISMATCH = 'rule_mismatch'`
- `MISSING_IN_PROTOCOL = 'missing_in_protocol'`
- `MISSING_IN_LAB_FEED = 'missing_in_lab_feed'`
- `MISSING_IN_BOTH = 'missing_in_both'`

### class `ResolutionAction`(StrEnum)

_(no docstring)_

Fields / values:

- `USE_PROTOCOL = 'use_protocol'`
- `USE_LAB_FEED = 'use_lab_feed'`
- `CORRECT = 'correct'`
- `BYPASS = 'bypass'`

### class `FieldStatus`(StrEnum)

_(no docstring)_

Fields / values:

- `MATCHED = 'matched'`
- `CORRECTED = 'corrected'`
- `BYPASSED = 'bypassed'`

### class `ValueSource`(StrEnum)

_(no docstring)_

Fields / values:

- `PROTOCOL = 'protocol'`
- `LAB_FEED = 'lab_feed'`
- `BOTH = 'both'`
- `REVIEWER = 'reviewer'`

### class `JobStatus`(StrEnum)

_(no docstring)_

Fields / values:

- `QUEUED = 'queued'`
- `RUNNING = 'running'`
- `SUCCEEDED = 'succeeded'`
- `FAILED = 'failed'`

### class `JobType`(StrEnum)

_(no docstring)_

Fields / values:

- `BUILD_FIELD_SPEC = 'phase1.build_field_spec'`
- `EXTRACT = 'phase1.extract'`
- `CHECK_CONSISTENCY = 'phase1.check_consistency'`

### class `WorkflowJob`(BaseModel)

Payload for jobs that act on one workflow.

Fields / values:

- `workflow_id: int`

### class `EventType`(StrEnum)

_(no docstring)_

Fields / values:

- `WORKFLOW_CREATED = 'workflow.created'`
- `FILE_UPLOADED = 'file.uploaded'`
- `STAGE_CHANGED = 'workflow.stage_changed'`
- `RUN_STARTED = 'run.started'`
- `FIELD_SPEC_DRAFTED = 'field_spec.drafted'`
- `FIELD_SPEC_EDITED = 'field_spec.edited'`
- `FIELD_SPEC_CONFIRMED = 'field_spec.confirmed'`
- `EXTRACTION_COMPLETED = 'extraction.completed'`
- `CONSISTENCY_COMPLETED = 'consistency.completed'`
- `TICKET_OPENED = 'ticket.opened'`
- `TICKET_RESOLVED = 'ticket.resolved'`
- `TICKETS_SUPERSEDED = 'tickets.superseded'`
- `PHASE1_COMPLETED = 'phase1.completed'`
- `JOB_FAILED = 'job.failed'`

### class `WorkflowCreated`(BaseModel)

_(no docstring)_

Fields / values:

- `protocol_number: str`
- `title: str`

### class `FileUploaded`(BaseModel)

_(no docstring)_

Fields / values:

- `kind: FileKind`
- `filename: str`
- `size_bytes: int`
- `sha256: str`
- `replaced: bool`

### class `StageChanged`(BaseModel)

_(no docstring)_

Fields / values:

- `from_stage: Stage`
- `to_stage: Stage`
- `from_status: WorkflowStatus`
- `to_status: WorkflowStatus`
- `detail: str | None` = `None`

### class `RunStarted`(BaseModel)

_(no docstring)_

Fields / values:

- `run_no: int`
- `rerun: bool`

### class `FieldSpecDrafted`(BaseModel)

_(no docstring)_

Fields / values:

- `fields: int`
- `from_protocol: int`
- `from_templates: int`
- `carried_over: int` = `0`
- `fingerprint: str`

### class `FieldSpecEdited`(BaseModel)

_(no docstring)_

Fields / values:

- `fields: int`

### class `FieldSpecConfirmed`(BaseModel)

_(no docstring)_

Fields / values:

- `fields: int`
- `fingerprint: str`
- `reused_from_workflow_id: int | None` = `None`

### class `ExtractionCompleted`(BaseModel)

_(no docstring)_

Fields / values:

- `run_no: int`
- `fields_requested: int`
- `protocol_passages: int`
- `protocol_rules: int`
- `protocol_rules_unverified: int`
- `lab_rules: int`

### class `ConsistencyCompleted`(BaseModel)

_(no docstring)_

Fields / values:

- `run_no: int`
- `matched: int`
- `tickets_opened: int`
- `unknown_lab_field_keys: list[str]` = `Field(default_factory=list)`

### class `TicketOpened`(BaseModel)

_(no docstring)_

Fields / values:

- `ticket_id: int`
- `field_key: str`
- `reason: TicketReason`

### class `TicketResolved`(BaseModel)

_(no docstring)_

Fields / values:

- `ticket_id: int`
- `field_key: str`
- `action: ResolutionAction`
- `rules: list[Rule] | None`
- `reason: str`

### class `TicketsSuperseded`(BaseModel)

_(no docstring)_

Fields / values:

- `run_no: int`
- `ticket_ids: list[int]`

### class `Phase1Completed`(BaseModel)

_(no docstring)_

Fields / values:

- `run_no: int`
- `matched: int`
- `corrected: int`
- `bypassed: int`
- `dataset_sha256: str`

### class `JobFailed`(BaseModel)

_(no docstring)_

Fields / values:

- `job_id: int`
- `job_type: str`
- `attempts: int`
- `error: str`

## `concord/models.py`

Database tables.

Rules, evidence and differences are stored as JSON columns: they are always read
and written whole, and their shape is defined by the Pydantic models in contracts.py.

### `utcnow`

```python
utcnow() -> datetime
```

The current time in UTC (all timestamps are stored timezone-aware).

### `enum_col`

```python
enum_col(enum_cls: type[StrEnum]) -> Enum
```

A column type that stores an enum as its plain string value.

Args:
    enum_cls: The StrEnum whose values the column holds.

Returns:
    A SQLAlchemy Enum type (not a native DB enum, so it is portable across SQLite
    and Postgres and readable in the raw table).

### `ts`

```python
ts(**kwargs: Any) -> Any
```

A timezone-aware timestamp column.

### class `User`(Base)

_(no docstring)_

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `email: Mapped[str]` = `mapped_column(String(255), unique=True)`
- `name: Mapped[str]` = `mapped_column(String(255))`
- `created_at: Mapped[datetime]` = `ts(default=utcnow)`

### class `Workflow`(Base)

One trial workflow (a tab in the frontend).

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `protocol_number: Mapped[str]` = `mapped_column(String(64), index=True)`
- `title: Mapped[str]` = `mapped_column(String(500))`
- `sponsor: Mapped[str | None]` = `mapped_column(String(255))`
- `phase: Mapped[str | None]` = `mapped_column(String(32))`
- `stage: Mapped[Stage]` = `mapped_column(enum_col(Stage), default=Stage.FILES)`
- `status: Mapped[WorkflowStatus]` = `mapped_column(enum_col(WorkflowStatus), default=WorkflowStatus.DRAFT, index=True)`
- `run_no: Mapped[int]` = `mapped_column(Integer, default=0)`
- `spec_fingerprint: Mapped[str | None]` = `mapped_column(String(64), index=True)`
- `spec_confirmed_at: Mapped[datetime | None]` = `ts()`
- `spec_confirmed_by: Mapped[int | None]` = `mapped_column(ForeignKey('users.id'))`
- `spec_reused_from: Mapped[int | None]` = `mapped_column(Integer)`
- `owner_id: Mapped[int]` = `mapped_column(ForeignKey('users.id'))`
- `created_at: Mapped[datetime]` = `ts(default=utcnow)`
- `updated_at: Mapped[datetime]` = `ts(default=utcnow, onupdate=utcnow)`
- `owner: Mapped[User]` = `relationship(foreign_keys=[owner_id])`
- `files: Mapped[list['SourceFile']]` = `relationship(back_populates='workflow', cascade='all, delete-orphan', order_by='SourceFile.kind')`
- `tickets: Mapped[list['Ticket']]` = `relationship(back_populates='workflow', cascade='all, delete-orphan', order_by='Ticket.id')`
- `fields: Mapped[list['FieldDefinition']]` = `relationship(cascade='all, delete-orphan', order_by='FieldDefinition.position')`

#### `file`

```python
file(self, kind: FileKind) -> 'SourceFile | None'
```

The uploaded file of a kind, or None if it has not been uploaded.

### class `SourceFile`(Base)

One uploaded input: protocol, lab feed, or an optional CRF/SAP template.

Re-uploading a kind replaces the row.

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `workflow_id: Mapped[int]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'), index=True)`
- `kind: Mapped[FileKind]` = `mapped_column(enum_col(FileKind))`
- `filename: Mapped[str]` = `mapped_column(String(255))`
- `content_type: Mapped[str | None]` = `mapped_column(String(127))`
- `size_bytes: Mapped[int]`
- `sha256: Mapped[str]` = `mapped_column(String(64))`
- `storage_key: Mapped[str]` = `mapped_column(String(500))`
- `uploaded_by: Mapped[int]` = `mapped_column(ForeignKey('users.id'))`
- `uploaded_at: Mapped[datetime]` = `ts(default=utcnow)`
- `workflow: Mapped[Workflow]` = `relationship(back_populates='files')`

### class `FieldDefinition`(Base)

One field of the workflow's field spec (see contracts.FieldSpec).

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `workflow_id: Mapped[int]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'), index=True)`
- `position: Mapped[int]` = `mapped_column(Integer, default=0)`
- `key: Mapped[str]` = `mapped_column(String(128))`
- `label: Mapped[str]` = `mapped_column(String(255))`
- `description: Mapped[str]` = `mapped_column(Text, default='')`
- `found_in: Mapped[FieldOrigin]` = `mapped_column(enum_col(FieldOrigin), default=FieldOrigin.PROTOCOL, server_default='protocol')`
- `protocol_location: Mapped[str]` = `mapped_column(Text, default='', server_default='')`
- `source_template: Mapped[TemplateSource | None]` = `mapped_column(enum_col(TemplateSource))`
- `template_location: Mapped[str]` = `mapped_column(Text, default='')`
- `parameter: Mapped[str]` = `mapped_column(String(128), default='')`
- `loinc_code: Mapped[str | None]` = `mapped_column(String(32))`
- `search_terms: Mapped[list[str]]` = `mapped_column(JSON, default=list)`
- `timepoint: Mapped[str]` = `mapped_column(String(64), default='', server_default='')`
- `origin: Mapped[str]` = `mapped_column(String(16), default='llm')`

### class `ExtractedRule`(Base)

A rule read from the protocol (by the LLM) or the lab feed (one CSV row).

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `workflow_id: Mapped[int]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'), index=True)`
- `run_no: Mapped[int]` = `mapped_column(Integer, index=True)`
- `field_key: Mapped[str]` = `mapped_column(String(128))`
- `source: Mapped[ValueSource]` = `mapped_column(enum_col(ValueSource))`
- `rule: Mapped[dict[str, Any]]` = `mapped_column(JSON)`
- `evidence: Mapped[dict[str, Any]]` = `mapped_column(JSON, default=dict)`
- `verified: Mapped[bool]` = `mapped_column(Boolean, default=True)`
- `note: Mapped[str]` = `mapped_column(Text, default='')`
- `created_at: Mapped[datetime]` = `ts(default=utcnow)`

### class `Ticket`(Base)

A field that needs a person: the sources disagree, or the field is missing.

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `workflow_id: Mapped[int]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'), index=True)`
- `run_no: Mapped[int]` = `mapped_column(Integer, index=True)`
- `field_key: Mapped[str]` = `mapped_column(String(128))`
- `reason: Mapped[TicketReason]` = `mapped_column(enum_col(TicketReason))`
- `protocol_rules: Mapped[list[dict[str, Any]]]` = `mapped_column(JSON, default=list)`
- `lab_rules: Mapped[list[dict[str, Any]]]` = `mapped_column(JSON, default=list)`
- `differences: Mapped[list[dict[str, Any]]]` = `mapped_column(JSON, default=list)`
- `previous_ticket_id: Mapped[int | None]` = `mapped_column(Integer)`
- `status: Mapped[TicketStatus]` = `mapped_column(enum_col(TicketStatus), default=TicketStatus.OPEN, index=True)`
- `action: Mapped[ResolutionAction | None]` = `mapped_column(enum_col(ResolutionAction))`
- `resolved_rules: Mapped[list[dict[str, Any]] | None]` = `mapped_column(JSON)`
- `resolution_reason: Mapped[str | None]` = `mapped_column(Text)`
- `resolved_by: Mapped[int | None]` = `mapped_column(ForeignKey('users.id'))`
- `resolved_at: Mapped[datetime | None]` = `ts()`
- `opened_at: Mapped[datetime]` = `ts(default=utcnow)`
- `workflow: Mapped[Workflow]` = `relationship(back_populates='tickets')`

### class `ValidatedField`(Base)

Phase 1's output: the rules each field carries into the CRF and SAP.

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `workflow_id: Mapped[int]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'), index=True)`
- `run_no: Mapped[int]` = `mapped_column(Integer)`
- `field_key: Mapped[str]` = `mapped_column(String(128))`
- `rules: Mapped[list[dict[str, Any]] | None]` = `mapped_column(JSON)`
- `status: Mapped[FieldStatus]` = `mapped_column(enum_col(FieldStatus))`
- `source: Mapped[ValueSource]` = `mapped_column(enum_col(ValueSource))`
- `evidence: Mapped[dict[str, Any]]` = `mapped_column(JSON, default=dict)`
- `ticket_id: Mapped[int | None]` = `mapped_column(ForeignKey('tickets.id'))`
- `updated_at: Mapped[datetime]` = `ts(default=utcnow, onupdate=utcnow)`

### class `Artifact`(Base)

A file the pipeline produced: the protocol as JSON, the validated dataset, later CRF/SAP.

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `workflow_id: Mapped[int]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'), index=True)`
- `run_no: Mapped[int]` = `mapped_column(Integer)`
- `kind: Mapped[ArtifactKind]` = `mapped_column(enum_col(ArtifactKind))`
- `filename: Mapped[str]` = `mapped_column(String(255))`
- `storage_key: Mapped[str]` = `mapped_column(String(500))`
- `size_bytes: Mapped[int]`
- `sha256: Mapped[str]` = `mapped_column(String(64))`
- `created_at: Mapped[datetime]` = `ts(default=utcnow)`

### class `Job`(Base)

A unit of background work. The API inserts rows; the worker claims and runs them.

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `workflow_id: Mapped[int | None]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'), index=True)`
- `type: Mapped[str]` = `mapped_column(String(64), index=True)`
- `payload: Mapped[dict[str, Any]]` = `mapped_column(JSON, default=dict)`
- `status: Mapped[JobStatus]` = `mapped_column(enum_col(JobStatus), default=JobStatus.QUEUED, index=True)`
- `attempts: Mapped[int]` = `mapped_column(default=0)`
- `max_attempts: Mapped[int]` = `mapped_column(default=3)`
- `run_after: Mapped[datetime]` = `ts(default=utcnow, index=True)`
- `locked_at: Mapped[datetime | None]` = `ts()`
- `finished_at: Mapped[datetime | None]` = `ts()`
- `last_error: Mapped[str | None]` = `mapped_column(Text)`
- `created_at: Mapped[datetime]` = `ts(default=utcnow)`

### class `Event`(Base)

Append-only record of everything that happened. Doubles as the audit trail.

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `workflow_id: Mapped[int | None]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'), index=True)`
- `type: Mapped[str]` = `mapped_column(String(64), index=True)`
- `actor_id: Mapped[int | None]` = `mapped_column(ForeignKey('users.id'))`
- `payload: Mapped[dict[str, Any]]` = `mapped_column(JSON, default=dict)`
- `created_at: Mapped[datetime]` = `ts(default=utcnow)`

### class `Notification`(Base)

_(no docstring)_

Fields / values:

- `id: Mapped[int]` = `mapped_column(primary_key=True)`
- `user_id: Mapped[int]` = `mapped_column(ForeignKey('users.id'), index=True)`
- `event_id: Mapped[int]` = `mapped_column(ForeignKey('events.id'))`
- `workflow_id: Mapped[int | None]` = `mapped_column(ForeignKey('workflows.id', ondelete='CASCADE'))`
- `title: Mapped[str]` = `mapped_column(String(255))`
- `body: Mapped[str]` = `mapped_column(Text, default='')`
- `read_at: Mapped[datetime | None]` = `ts()`
- `created_at: Mapped[datetime]` = `ts(default=utcnow)`

## `concord/queue.py`

A small job queue stored in the database.

The API enqueues jobs in the same transaction as the state change that causes them,
so a job is never lost or orphaned. The worker claims one job at a time with a
conditional UPDATE, which is safe with several workers on SQLite or Postgres.
(On Postgres, `SELECT ... FOR UPDATE SKIP LOCKED` is a later optimisation.)

### `enqueue`

```python
enqueue(session: Session, job_type: JobType, payload: BaseModel, *, workflow_id: int | None=None, delay_seconds: float=0) -> Job
```

Add a job to the queue (in the caller's transaction, so it commits with the change).

Args:
    session: Open session (caller commits).
    job_type: Which handler runs it.
    payload: Its input (validated again by the worker).
    workflow_id: The workflow it belongs to, if any.
    delay_seconds: Do not run before this many seconds from now.

Returns:
    The new Job row.

### `claim_next`

```python
claim_next(session: Session) -> Job | None
```

Mark the oldest due job as running and return it, or None if nothing is due.

### `mark_succeeded`

```python
mark_succeeded(session: Session, job_id: int) -> None
```

Record that a job finished successfully.

### `mark_failed`

```python
mark_failed(session: Session, job_id: int, error: str, *, permanent: bool=False) -> Job | None
```

Requeue with backoff, or give up. Returns the job if it gave up.

Args:
    session: Open session (caller commits).
    job_id: The job that failed.
    error: The error message (stored, truncated to 4000 chars).
    permanent: Give up now; retrying cannot help (bad file, wrong API key, no credits).

Returns:
    The job when it will not be retried, else None.

## `concord/worker.py`

Background worker: claims jobs from the database and runs their handlers.

Run it next to the API:  python -m concord.worker
Run a single pass:       python -m concord.worker --once

### `is_permanent`

```python
is_permanent(exc: Exception) -> bool
```

Errors that retrying cannot fix: bad input files, or the LLM account/key/model is wrong.

Args:
    exc: The exception a handler raised.

Returns:
    True to fail the job (and the workflow) at once instead of retrying.

### `run_once`

```python
run_once(factory: sessionmaker[Session] | None=None) -> bool
```

Run one due job. Returns False when there was nothing to do.

### `run_until_idle`

```python
run_until_idle(max_jobs: int=100) -> int
```

Run due jobs until none are left. Used by tests and `--once`.

### `main`

```python
main() -> None
```

Command line entry: `python -m concord.worker` polls forever; `--once` drains the queue.

## `concord/events.py`

Record events (the audit trail) and turn the ones people care about into notifications.

### `emit`

```python
emit(session: Session, event_type: EventType, *, workflow: Workflow | None, payload: BaseModel, actor_id: int | None=None) -> Event
```

Record an event (audit trail) and, when it matters to a person, a notification.

Args:
    session: Open session (caller commits).
    event_type: What happened.
    workflow: The workflow it concerns (None for global events).
    payload: The event's typed details (a contracts.py model).
    actor_id: Who did it; None means the system.

Returns:
    The new Event row.

### `_notification_text` (internal)

```python
_notification_text(event_type: EventType, workflow: Workflow | None, payload: BaseModel) -> tuple[str, str] | None
```

Title and body for the owner's notification, or None when the event isn't one.

Only stage changes notify: needs review, failed, complete, or moved to a new stage.

## `concord/storage.py`

File storage. Local disk for now; an S3/MinIO class with the same methods can replace it.

### class `LocalStorage`

_(no docstring)_

#### `__init__`

```python
__init__(self, root: Path)
```

_(no docstring)_

#### `make_key`

```python
make_key(self, workflow_id: int, kind: FileKind | ArtifactKind, filename: str) -> str
```

A new, unique storage key: workflows/<id>/<kind>/<random>_<safe filename>.

#### `path`

```python
path(self, key: str) -> Path
```

Absolute path of a storage key; refuses keys that would escape the storage root.

#### `save`

```python
save(self, key: str, stream: BinaryIO) -> tuple[int, str]
```

Write the stream to storage. Returns (size in bytes, sha256 hex).

#### `delete`

```python
delete(self, key: str) -> None
```

Delete a stored file (no error if it is already gone).

### `get_storage`

```python
get_storage() -> LocalStorage
```

The configured file storage (local disk under `storage_dir`).

## `concord/config.py`

_(no docstring)_

### class `Settings`(BaseSettings)

Runtime settings. Read from environment variables prefixed CONCORD_ or from .env.

Fields / values:

- `database_url: str` = `'sqlite:///./concord.db'`
- `storage_dir: Path` = `Path('./storage')`
- `cors_origins: list[str]` = `['http://localhost:5173']`
- `worker_poll_seconds: float` = `1.0`
- `job_max_attempts: int` = `3`
- `sse_poll_seconds: float` = `2.0`
- `dev_user_email: str` = `'priya.nair@example.org'`
- `dev_user_name: str` = `'Priya Nair'`
- `llm_base_url: str` = `'http://localhost:11434'`
- `llm_model: str` = `'glm-5.3-flash'`
- `llm_api_key: SecretStr | None` = `Field(default=None, validation_alias=AliasChoices('OLLAMA_API_KEY', 'CONCORD_LLM_API_KEY'))`
- `llm_timeout_seconds: float` = `180.0`
- `llm_enforce_schema: bool` = `False`
- `llm_think: bool | str | None` = `False`
- `llm_max_retries: int` = `2`
- `llm_num_ctx: int` = `0`
- `embed_model: str` = `''`
- `spec_batch_size: int` = `60`
- `discovery_batch_chars: int` = `9000`
- `passage_max_chars: int` = `2000`
- `extract_top_k: int` = `5`
- `search_exclude_sections: list[str]` = `['summary of changes', 'protocol amendment', 'list of abbreviations']`
- `pdf_ocr: bool` = `False`

### `get_settings`

```python
get_settings() -> Settings
```

The process-wide settings (cached; tests clear the cache to change them).

## `concord/api/routes/workflows.py`

Workflows: create, start/re-run Phase 1, and read its results.

### `to_out`

```python
to_out(db: Session, wf: Workflow) -> WorkflowOut
```

A workflow as the frontend sees it (with derived counts and flags).

### `GET /api/v1/workflows`

```python
list_workflows(db: DB, status: WorkflowStatus | None=None) -> list[WorkflowOut]
```

All workflows, most recently changed first (optionally only one status).

### `POST /api/v1/workflows`

```python
create_workflow(body: WorkflowCreate, db: DB, user: CurrentUser) -> WorkflowOut
```

Create a workflow (stage: files). Upload the protocol and lab feed next; the CRF
and SAP templates are optional.

### `GET /api/v1/workflows/{workflow_id}`

```python
get_workflow(workflow_id: int, db: DB) -> WorkflowOut
```

One workflow with its files, missing files, open ticket count and re-run flag.

### `POST /api/v1/workflows/{workflow_id}/start`

```python
start_phase1(workflow_id: int, db: DB, user: CurrentUser) -> WorkflowOut
```

Start Phase 1 once the protocol and lab feed are uploaded. The work runs in the worker.

422 when files are missing; 409 when it has already started.

### `POST /api/v1/workflows/{workflow_id}/rerun`

```python
rerun_phase1(workflow_id: int, db: DB, user: CurrentUser) -> WorkflowOut
```

Run Phase 1 again, e.g. after uploading a corrected protocol or lab feed.

Open tickets are superseded. If the protocol and templates are unchanged, the
confirmed field spec is reused and the run goes straight to extraction; if the
protocol changed, fields are found again and the confirmed ones carried over for
review. 409 while something runs or once Phase 2 has started.

### `GET /api/v1/workflows/{workflow_id}/fields`

```python
validated_fields(workflow_id: int, db: DB) -> list[ValidatedField]
```

Validated fields so far (matched, corrected or bypassed).

### `GET /api/v1/workflows/{workflow_id}/extracted`

```python
extracted_rules(workflow_id: int, db: DB, run: int | None=None) -> list[ExtractedRule]
```

Raw rules from both sources for a run (default: the current run).

### `GET /api/v1/workflows/{workflow_id}/dataset`

```python
dataset(workflow_id: int, db: DB) -> dict[str, Any]
```

The validated dataset (Phase 1 output), as written when Phase 1 completed.

404 until Phase 1 has completed at least once.

### `GET /api/v1/workflows/{workflow_id}/dataset/preview`

```python
dataset_preview(workflow_id: int, db: DB) -> dict[str, Any]
```

The dataset as it stands now, with unresolved fields shown as 'pending'.

### `GET /api/v1/workflows/{workflow_id}/artifacts`

```python
list_artifacts(workflow_id: int, db: DB) -> list[Artifact]
```

Files the pipeline produced (protocol JSON, validated datasets), newest first.

### `GET /api/v1/artifacts/{artifact_id}/download`

```python
download_artifact(artifact_id: int, db: DB) -> FileResponse
```

Download a produced file.

### `GET /api/v1/workflows/{workflow_id}/events`

```python
activity(workflow_id: int, db: DB) -> list[Event]
```

The workflow's audit trail, newest first.

## `concord/api/routes/files.py`

Uploading and downloading source files: protocol and lab feed; CRF/SAP templates optional.

### `validate_upload`

```python
validate_upload(kind: FileKind, path: Path) -> None
```

Check a stored upload can be read, so problems show up now and not in the worker.

Args:
    kind: Which source file it is.
    path: Where it was saved.

Raises:
    Invalid: With a message (and, for the lab feed, every bad line).

### `PUT /api/v1/workflows/{workflow_id}/files/{kind}`

```python
upload_file(workflow_id: int, kind: FileKind, file: UploadFile, db: DB, user: CurrentUser) -> SourceFile
```

Upload (or replace) a source file (the CRF and SAP templates are optional).

Allowed before Phase 1 starts, and afterwards whenever Phase 1 can be re-run
(nothing running, Phase 2 not started). After replacing a file, call
POST /workflows/{id}/rerun to check it.

### `GET /api/v1/workflows/{workflow_id}/files`

```python
list_files(workflow_id: int, db: DB) -> list[SourceFile]
```

The workflow's uploaded source files.

### `GET /api/v1/files/{file_id}/download`

```python
download_file(file_id: int, db: DB) -> FileResponse
```

Download an uploaded source file. 404 if the id is unknown.

## `concord/api/routes/field_spec.py`

Field spec review (edit + confirm) and the lab feed CSV template.

### `_view` (internal)

```python
_view(wf: Workflow) -> FieldSpecView
```

The workflow's field spec with its confirmation state.

### `GET /api/v1/workflows/{workflow_id}/field-spec`

```python
get_field_spec(workflow_id: int, db: DB) -> FieldSpecView
```

The fields Phase 1 will fill: found in the protocol by the LLM, plus any field
only the optional CRF/SAP templates ask for.

### `PUT /api/v1/workflows/{workflow_id}/field-spec`

```python
update_field_spec(workflow_id: int, body: FieldSpecUpdate, db: DB, user: CurrentUser) -> FieldSpecView
```

Replace the draft field spec (add, edit or remove fields) before confirming it.

409 unless the workflow is waiting for field spec review.

### `POST /api/v1/workflows/{workflow_id}/field-spec/confirm`

```python
confirm_field_spec(workflow_id: int, db: DB, user: CurrentUser) -> FieldSpecView
```

Confirm the field spec; extraction starts. It is reused for re-runs and for other
workflows with the identical protocol and templates.

### `GET /api/v1/lab-feed/template.csv`

```python
lab_feed_template() -> PlainTextResponse
```

A blank lab feed CSV with the required columns and two example rows.

### `GET /api/v1/workflows/{workflow_id}/lab-feed-template.csv`

```python
workflow_lab_feed_template(workflow_id: int, db: DB) -> PlainTextResponse
```

A lab feed CSV pre-filled with one row per field of this workflow's spec.

## `concord/api/routes/tickets.py`

Tickets: fields that need a person (mismatched or missing rules).

### `_load` (internal)

```python
_load(db: DB, ticket_id: int) -> Ticket
```

Load a ticket by id, or raise NotFound (404).

### `GET /api/v1/workflows/{workflow_id}/tickets`

```python
list_tickets(workflow_id: int, db: DB, status: TicketStatus | None=None, run: int | None=None, all_runs: bool=False) -> list[Ticket]
```

Tickets of the current run (or `run=n`, or `all_runs=true`), optionally by status.

### `GET /api/v1/tickets/{ticket_id}`

```python
get_ticket(ticket_id: int, db: DB) -> Ticket
```

One ticket: both sides' rules with evidence, and exactly what differs.

### `POST /api/v1/tickets/{ticket_id}/resolve`

```python
resolve(ticket_id: int, body: ResolveTicket, db: DB, user: CurrentUser) -> Ticket
```

Resolve a ticket (use protocol, use lab feed, correct with rules) or bypass it.

Closing the last open ticket writes the validated dataset and moves the
workflow to CRF generation.
