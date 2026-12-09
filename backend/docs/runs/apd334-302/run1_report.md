# Phase 1 run: Prot_000.pdf

- LLM: `qwen3:8b` at `http://localhost:11434`

## 1. Field spec drafted by the LLM

| key | parameter | template | location |
|---|---|---|---|
| `alt_hepatotoxicity_stop` | ALT / AST | both | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 3; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.1 Liver test monitoring; SAP > Statistical Analysis Plan Template > 9 Safety analyses > 9.4 Laboratory data > Table 1, row 3 |
| `platelet_count_screening_exclusion` | Platelet count | crf | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.1 Hematology > Table 2, row 5; CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 1 |
| `creatinine_clearance_screening_exclusion` | Creatinine clearance | crf | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 4; CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 1 |
| `total_bilirubin_screening_exclusion` | Total bilirubin | crf | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 2; CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 1 |
| `absolute_neutrophil_count_dose_reduction` | ANC | both | CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 1; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 2; SAP > Statistical Analysis Plan Template > 9 Safety analyses > 9.4 Laboratory data > Table 1, row 4 |
| `absolute_lymphocyte_count_monitoring` | ALC | both | CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 1; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 3; SAP > Statistical Analysis Plan Template > 9 Safety analyses > 9.4 Laboratory data > Table 1, row 2 |

Reviewer replaced the draft with the reviewed spec (12 fields; see field_spec_reviewed.json).
Reviewed fields whose parameter the draft did not have: wbc_eligibility, anc_eligibility, lymphocyte_eligibility, hemoglobin_eligibility, alt_ast_eligibility, hba1c_exclusion, liver_injury_stopping, anc_on_treatment, alc_interruption.

## 2. Protocol parsing

- 317 passages (from cache)

## 3. Rules found in the protocol

| field | rule | verified | page | quote / note |
|---|---|---|---|---|
| `alc_interruption` | absolute lymphocyte count < 200 -> interrupt_dosing | **no** | 55 | If the ALC is confirmed below the 200 cells/µL limit, study treatment should be interrupted and should not be reinitiated if the ALC remains — Quote not found in the protocol text. |
| `alc_interruption` | absolute lymphocyte count > 500 -> monitor | yes | 55 | Re-initiation of the study treatment can only be considered when ALC > 500 cells/µL. |
| `alt_ast_eligibility` | ALT <= 2 xULN -> exclude | yes | 5 | aspartate aminotransferase (AST) and alanine aminotransferase (ALT) levels ≤ 2.0 × ULN. |
| `alt_ast_eligibility` | ALT > 8 xULN -> discontinue | yes | 35 | ALT or AST > 8 × ULN |
| `alt_ast_eligibility` | ALT > 5 xULN -> interrupt_dosing | yes | 35 | ALT or AST > 5 × ULN for > 2 weeks |
| `alt_ast_eligibility` | ALT > 3 xULN -> monitor | yes | 35 | ALT or AST > 3 × ULN and (total bilirubin > 2 × ULN or international normalized ratio > 1.5) |
| `alt_ast_eligibility` | ALT > 3 xULN -> monitor | yes | 35 | ALT or AST > 3 × ULN with the appearance of fatigue, nausea, vomiting, right upper quadrant pain or tenderness, fever, rash, and/or eosinoph |
| `anc_eligibility` | absolute neutrophil count >= 1.5 xULN -> exclude | yes | 5 | white blood cell count ≥ 3.5 × 10 9 /L with absolute neutrophil count (ANC) ≥ 1.5 × 10 9 /L |
| `anc_eligibility` | absolute neutrophil count >= 1.5 xULN -> exclude | yes | 31 | white blood cell count ≥ 3.5 × 10 9 /L with absolute neutrophil count (ANC) ≥ 1.5 × 10 9 /L |
| `anc_on_treatment` | absolute neutrophil count >= 1.5 xULN -> exclude | yes | 5 | white blood cell count ≥ 3.5 × 10 9 /L with absolute neutrophil count (ANC) ≥ 1.5 × 10 9 /L |
| `anc_on_treatment` | absolute neutrophil count < 1000 -> interrupt_dosing | yes | 55 | ANC < 1000 cells/μL |
| `anc_on_treatment` | absolute neutrophil count > 500 -> monitor | yes | 55 | repeat CBC with differentials weekly until ALC > 500 cells/µL |
| `bilirubin_eligibility` | total bilirubin <= 1.5 xULN -> exclude | yes | 5 | total bilirubin level ≤ 1.5 × the upper limit of normal (ULN) range |
| `crcl_eligibility` | estimated glomerular filtration rate >= 30 -> exclude | yes | 5 | Adequate renal function defined by an estimated glomerular filtration rate ≥ 30 mL/min/1.73 m 2 by the Chronic Kidney Disease Epidemiology C |
| `hba1c_exclusion` | HbA1c > 9 -> exclude | yes | 8 | Uncontrolled diabetes as determined by hemoglobin A1c (HbA1c) > 9% at screening, or subjects with diabetes with significant comorbid conditi |
| `hemoglobin_eligibility` | Hemoglobin >= 8 -> exclude | yes | 5 | hemoglobin ≥ 8 g/dL |
| `hemoglobin_eligibility` | Hemoglobin >= 8 -> exclude | yes | 31 | hemoglobin ≥ 8 g/dL |
| `liver_injury_stopping` | ALT > 8 xULN -> discontinue | yes | 35 | ALT or AST > 8 × ULN |
| `liver_injury_stopping` | ALT > 5 xULN -> discontinue | yes | 35 | ALT or AST > 5 × ULN for > 2 weeks |
| `liver_injury_stopping` | ALT > 3 xULN -> discontinue | yes | 35 | ALT or AST > 3 × ULN and (total bilirubin > 2 × ULN or international normalized ratio > 1.5) |
| `liver_injury_stopping` | ALT > 3 xULN -> discontinue | yes | 35 | ALT or AST > 3 × ULN with the appearance of fatigue, nausea, vomiting, right upper quadrant pain or tenderness, fever, rash, and/or eosinoph |
| `lymphocyte_eligibility` | lymphocyte count >= 0.8 xULN -> exclude | yes | 5 | lymphocyte count ≥ 0.8 × 10 9 /L |
| `platelet_eligibility` | platelet count >= 100 -> exclude | yes | 5 | platelet count ≥ 100 × 10 9 /L |
| `platelet_eligibility` | platelet count >= 100 -> exclude | yes | 31 | platelet count ≥ 100 × 10 9 /L |
| `wbc_eligibility` | White blood cell count >= 3.5 xULN -> exclude | yes | 5 | white blood cell count ≥ 3.5 × 10 9 /L |

## 4. Consistency check

| field | status |
|---|---|

## 5. Tickets (12)

### `wbc_eligibility`: rule_mismatch

Protocol: White blood cell count >= 3.5 xULN -> exclude

Lab feed: White blood cell count < 3.5 10^9/L -> exclude (screening)

- comparator: protocol `>=` vs lab `<`
- threshold_basis: protocol `xULN` vs lab `absolute`
- timepoint: protocol `any` vs lab `screening`

### `anc_eligibility`: rule_mismatch

Protocol: absolute neutrophil count >= 1.5 xULN -> exclude; absolute neutrophil count >= 1.5 xULN -> exclude

Lab feed: Absolute neutrophil count < 1.5 10^9/L -> exclude (screening)

- comparator: protocol `>=` vs lab `<`
- threshold_basis: protocol `xULN` vs lab `absolute`
- timepoint: protocol `any` vs lab `screening`
- rule: protocol `absolute neutrophil count >= 1.5 xULN [any] -> exclude` vs lab `None`

### `lymphocyte_eligibility`: rule_mismatch

Protocol: lymphocyte count >= 0.8 xULN -> exclude

Lab feed: Lymphocyte count < 800 cells/uL -> exclude (screening)

- comparator: protocol `>=` vs lab `<`
- threshold_basis: protocol `xULN` vs lab `absolute`
- timepoint: protocol `any` vs lab `screening`

### `platelet_eligibility`: rule_mismatch

Protocol: platelet count >= 100 -> exclude; platelet count >= 100 -> exclude

Lab feed: Platelet count < 100 10^9/L -> exclude (screening)

- comparator: protocol `>=` vs lab `<`
- threshold: protocol `100` vs lab `100 10^9/L`
- timepoint: protocol `any` vs lab `screening`
- rule: protocol `platelet count >= 100 [any] -> exclude` vs lab `None`

### `hemoglobin_eligibility`: rule_mismatch

Protocol: Hemoglobin >= 8 -> exclude; Hemoglobin >= 8 -> exclude

Lab feed: Hemoglobin < 80 g/L -> exclude (screening)

- comparator: protocol `>=` vs lab `<`
- threshold: protocol `8` vs lab `80 g/L`
- timepoint: protocol `any` vs lab `screening`
- rule: protocol `Hemoglobin >= 8 [any] -> exclude` vs lab `None`

### `bilirubin_eligibility`: rule_mismatch

Protocol: total bilirubin <= 1.5 xULN -> exclude

Lab feed: Total bilirubin > 1.5 xULN -> exclude (screening)

- comparator: protocol `<=` vs lab `>`
- timepoint: protocol `any` vs lab `screening`

### `alt_ast_eligibility`: rule_mismatch

Protocol: ALT <= 2 xULN -> exclude; ALT > 8 xULN -> discontinue; ALT > 5 xULN -> interrupt_dosing; ALT > 3 xULN -> monitor; ALT > 3 xULN -> monitor

Lab feed: ALT > 3 xULN -> exclude (screening); AST > 3 xULN -> exclude (screening)

- rule: protocol `ALT <= 2 xULN [any] -> exclude` vs lab `None`
- rule: protocol `ALT > 8 xULN [any] -> discontinue` vs lab `None`
- rule: protocol `ALT > 5 xULN [any] -> interrupt_dosing` vs lab `None`
- timepoint: protocol `any` vs lab `screening`
- action: protocol `monitor` vs lab `exclude`
- parameter: protocol `ALT` vs lab `AST`
- timepoint: protocol `any` vs lab `screening`
- action: protocol `monitor` vs lab `exclude`

### `crcl_eligibility`: rule_mismatch

Protocol: estimated glomerular filtration rate >= 30 -> exclude

Lab feed: Creatinine clearance < 30 mL/min -> exclude (screening)

- parameter: protocol `estimated glomerular filtration rate` vs lab `Creatinine clearance`
- comparator: protocol `>=` vs lab `<`
- threshold: protocol `30` vs lab `30 mL/min`
- timepoint: protocol `any` vs lab `screening`

### `hba1c_exclusion`: missing_in_lab_feed

Protocol: HbA1c > 9 -> exclude

Lab feed: none

- rule: protocol `HbA1c > 9 [any] -> exclude` vs lab `None`

### `liver_injury_stopping`: rule_mismatch

Protocol: ALT > 8 xULN -> discontinue; ALT > 5 xULN -> discontinue; ALT > 3 xULN -> discontinue; ALT > 3 xULN -> discontinue

Lab feed: ALT > 8 xULN -> discontinue; AST > 8 xULN -> discontinue; ALT > 5 xULN -> discontinue; for > 2 weeks; AST > 5 xULN -> discontinue; for > 2 weeks

- action_detail: protocol `None` vs lab `for > 2 weeks`
- parameter: protocol `ALT` vs lab `AST`
- threshold: protocol `3 xULN` vs lab `8 xULN`
- parameter: protocol `ALT` vs lab `AST`
- threshold: protocol `3 xULN` vs lab `5 xULN`
- action_detail: protocol `None` vs lab `for > 2 weeks`

### `anc_on_treatment`: rule_mismatch

Protocol: absolute neutrophil count >= 1.5 xULN -> exclude; absolute neutrophil count < 1000 -> interrupt_dosing; absolute neutrophil count > 500 -> monitor

Lab feed: Absolute neutrophil count < 1000 cells/uL -> monitor; monitor closely for serious infection

- rule: protocol `absolute neutrophil count >= 1.5 xULN [any] -> exclude` vs lab `None`
- threshold: protocol `1000` vs lab `1000 cells/uL`
- action: protocol `interrupt_dosing` vs lab `monitor`
- action_detail: protocol `None` vs lab `monitor closely for serious infection`
- rule: protocol `absolute neutrophil count > 500 [any] -> monitor` vs lab `None`

### `alc_interruption`: rule_mismatch

Protocol: absolute lymphocyte count < 200 -> interrupt_dosing [unverified]; absolute lymphocyte count > 500 -> monitor

Lab feed: Absolute lymphocyte count < 200 cells/uL -> interrupt_dosing; re-initiate only when ALC > 500 cells/uL

- comparator: protocol `>` vs lab `<`
- threshold: protocol `500` vs lab `200 cells/uL`
- action: protocol `monitor` vs lab `interrupt_dosing`
- action_detail: protocol `None` vs lab `re-initiate only when ALC > 500 cells/uL`

## 6. Review decisions (demo)

- `wbc_eligibility`: use_protocol (ok)
- `anc_eligibility`: use_protocol (ok)
- `lymphocyte_eligibility`: use_protocol (ok)
- `platelet_eligibility`: use_protocol (ok)
- `hemoglobin_eligibility`: use_protocol (ok)
- `bilirubin_eligibility`: use_protocol (ok)
- `alt_ast_eligibility`: use_protocol (ok)
- `crcl_eligibility`: use_protocol (ok)
- `hba1c_exclusion`: use_protocol (ok)
- `liver_injury_stopping`: use_protocol (ok)
- `anc_on_treatment`: use_protocol (ok)
- `alc_interruption`: use_protocol (ok)

## 7. Validated dataset

Summary: `{"matched": 0, "corrected": 12, "bypassed": 0, "total": 12}` (full file: validated_dataset.json)

## Timing

- total 188s, 13 LLM calls taking 187s
