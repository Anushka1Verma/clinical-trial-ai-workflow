# Phase 1 run: Prot_000.pdf

- LLM: `qwen3:8b` at `http://localhost:11434`

## 1. Field spec drafted from the protocol (templates matched in)

Templates uploaded: CRF and SAP. Fields: 11 found in the protocol (6 of them also asked for by a template), 2 asked for only by a template.

| key | test | timepoint | found in | protocol location | template location |
|---|---|---|---|---|---|
| `hematological_eligibility` | White blood cell count | screening | protocol | p. 5 (Other general inclusion criteria:) |  |
| `absolute_neutrophil_count_eligibility` | Absolute neutrophil count | screening | protocol | p. 5 (Other general inclusion criteria:); p. 31 (Other general inclusion criteria:) |  |
| `platelet_count_exclusion` | Platelet count | screening | both | p. 5 (Other general inclusion criteria:); p. 31 (Other general inclusion criteria:) | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.1 Hematology > Table 2, row 5 |
| `liver_function_eligibility` | ALT/AST | screening | protocol | p. 5 (Other general inclusion criteria:); p. 31 (Other general inclusion criteria:) |  |
| `total_bilirubin_exclusion` | Total bilirubin | screening | both | p. 5 (Other general inclusion criteria:); p. 31 (Other general inclusion criteria:) | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 2 |
| `renal_function_eligibility` | Estimated glomerular filtration rate | screening | protocol | p. 5 (Other general inclusion criteria:); p. 31 (Other general inclusion criteria:) |  |
| `hemoglobin_a1c_exclusion` | HbA1c | screening | both | p. 33 (Exclusions related to general health:) | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 5 |
| `alt_liver_injury_stop` | ALT/AST | any | both | p. 35 (5.1. Discontinuation from Study Treatment) | CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.1 Liver test monitoring; SAP > Statistical Analysis Plan Template > 9 Safety analyses > 9.4 Laboratory data > Table 1, row 3 |
| `alc_eligibility` | Absolute lymphocyte count | screening | protocol | p. 55 (9.8.4. Efficacy-Related Biomarkers) |  |
| `alc_low_reporting` | Absolute lymphocyte count | any | both | p. 55 (9.8.4. Efficacy-Related Biomarkers) | SAP > Statistical Analysis Plan Template > 9 Safety analyses > 9.4 Laboratory data > Table 1, row 2 |
| `anc_low_stop` | Absolute neutrophil count | any | both | p. 55 (9.8.4. Efficacy-Related Biomarkers) | CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 1; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 2 |
| `creatinine_clearance_stop` | Creatinine clearance | screening | template |  | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 4 |
| `hemoglobin_exclusion` | Hemoglobin | screening | template |  | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.1 Hematology > Table 2, row 6 |

Reviewer replaced the draft with the reviewed spec (12 fields; see field_spec_reviewed.json).
The draft found 12 of the 12 reviewed fields. Missing from the draft: none.

## 2. Protocol parsing

- 317 passages (from cache)

## 3. Rules found in the protocol

| field | rule | verified | page | quote / note |
|---|---|---|---|---|
| `alc_interruption` | absolute lymphocyte count < 200 cells/µL -> interrupt_dosing | yes | 55 | If the ALC is confirmed below the 200 cells/µL limit, study treatment should be interrupted and should not be reinitiated if the ALC remains<br>*code: unit read from the quote: absolute -> absolute cells/µL* |
| `alc_interruption` | absolute lymphocyte count > 500 cells/µL -> monitor | yes | 55 | Re-initiation of the study treatment can only be considered when ALC > 500 cells/µL.<br>*code: unit read from the quote: absolute -> absolute cells/µL* |
| `alt_ast_eligibility` | ALT > 2 xULN -> exclude (screening) | yes | 5 | Adequate hepatic function defined by a total bilirubin level ≤ 1.5 × the upper limit of normal (ULN) range and aspartate aminotransferase (A<br>*code: inclusion criterion: comparator <= -> > (the condition that excludes); eligibility criterion: timepoint any -> screening; quote names ALT and AST: one rule for each* |
| `alt_ast_eligibility` | AST > 2 xULN -> exclude (screening) | yes | 5 | Adequate hepatic function defined by a total bilirubin level ≤ 1.5 × the upper limit of normal (ULN) range and aspartate aminotransferase (A<br>*code: inclusion criterion: comparator <= -> > (the condition that excludes); eligibility criterion: timepoint any -> screening; quote names ALT and AST: one rule for each* |
| `anc_eligibility` | absolute neutrophil count < 1.5 10^9/L -> exclude (screening) | yes | 5 (also 31) | white blood cell count ≥ 3.5 × 10 9 /L with absolute neutrophil count (ANC) ≥ 1.5 × 10 9 /L<br>*code: inclusion criterion: comparator >= -> < (the condition that excludes); eligibility criterion: timepoint any -> screening; unit read from the quote: xULN -> absolute 10^9/L* |
| `anc_on_treatment` | Absolute neutrophil count < 1000 cells/μL -> monitor | yes | 55 | ANC < 1000 cells/μL<br>*code: unit read from the quote: absolute -> absolute cells/μL* |
| `anc_on_treatment` | Absolute lymphocyte count < 200 cells/µL -> interrupt_dosing | **no** | 55 | ALC < 200 cells/µL<br>*code: unit read from the quote: absolute -> absolute cells/µL* — Different test: 'Absolute lymphocyte count' is not the field's 'Absolute neutrophil count'. |
| `anc_on_treatment` | Absolute lymphocyte count < 200 -> discontinue | **no** | 55 | study treatment should be interrupted and should not be reinitiated if the ALC remains below this threshold — Threshold number is not in the quote. |
| `anc_on_treatment` | Absolute lymphocyte count > 500 cells/µL -> repeat_test | **no** | 55 | Investigators will repeat CBC with differentials weekly until ALC > 500 cells/µL<br>*code: unit read from the quote: absolute -> absolute cells/µL* — Different test: 'Absolute lymphocyte count' is not the field's 'Absolute neutrophil count'. |
| `anc_on_treatment` | Absolute lymphocyte count > 500 cells/µL -> monitor | **no** | 55 | Re-initiation of the study treatment can only be considered when ALC > 500 cells/µL<br>*code: unit read from the quote: absolute -> absolute cells/µL* — Different test: 'Absolute lymphocyte count' is not the field's 'Absolute neutrophil count'. |
| `bilirubin_eligibility` | total bilirubin > 1.5 xULN -> exclude (screening) | yes | 5 | a total bilirubin level ≤ 1.5 × the upper limit of normal (ULN) range<br>*code: inclusion criterion: comparator <= -> > (the condition that excludes); eligibility criterion: timepoint any -> screening* |
| `crcl_eligibility` | estimated glomerular filtration rate < 30 mL/min/1.73m2 -> exclude (screening) | **no** | 5 (also 31) | Adequate renal function defined by an estimated glomerular filtration rate ≥ 30 mL/min/1.73 m 2 by the Chronic Kidney Disease Epidemiology C<br>*code: inclusion criterion: comparator >= -> < (the condition that excludes); eligibility criterion: timepoint any -> screening; unit read from the quote: absolute -> absolute mL/min/1.73m2* — Different test: 'estimated glomerular filtration rate' is not the field's 'Creatinine clearance'. |
| `hba1c_exclusion` | Hemoglobin A1c > 9 % -> exclude (screening) | yes | 8 | Uncontrolled diabetes as determined by hemoglobin A1c (HbA1c) > 9% at screening, or subjects with diabetes with significant comorbid conditi<br>*code: eligibility criterion: timepoint any -> screening; unit read from the quote: xULN -> absolute %* |
| `hemoglobin_eligibility` | Hemoglobin < 8 g/dL -> exclude (screening) | yes | 5 (also 31) | hemoglobin ≥ 8 g/dL<br>*code: inclusion criterion: comparator >= -> < (the condition that excludes); eligibility criterion: timepoint any -> screening; unit read from the quote: absolute -> absolute g/dL* |
| `liver_injury_stopping` | ALT > 8 xULN -> discontinue | yes | 35 | ALT or AST > 8 × ULN<br>*code: quote names ALT and AST: one rule for each* |
| `liver_injury_stopping` | AST > 8 xULN -> discontinue | yes | 35 | ALT or AST > 8 × ULN<br>*code: quote names ALT and AST: one rule for each* |
| `liver_injury_stopping` | ALT > 5 xULN -> discontinue | yes | 35 | ALT or AST > 5 × ULN for > 2 weeks<br>*code: quote names ALT and AST: one rule for each* |
| `liver_injury_stopping` | AST > 5 xULN -> discontinue | yes | 35 | ALT or AST > 5 × ULN for > 2 weeks<br>*code: quote names ALT and AST: one rule for each* |
| `liver_injury_stopping` | ALT > 3 xULN -> discontinue | yes | 35 | ALT or AST > 3 × ULN and (total bilirubin > 2 × ULN or international normalized ratio > 1.5)<br>*code: quote names ALT and AST: one rule for each* |
| `liver_injury_stopping` | AST > 3 xULN -> discontinue | yes | 35 | ALT or AST > 3 × ULN and (total bilirubin > 2 × ULN or international normalized ratio > 1.5)<br>*code: quote names ALT and AST: one rule for each* |
| `lymphocyte_eligibility` | lymphocyte count < 0.8 10^9/L -> exclude (screening) | yes | 5 | lymphocyte count ≥ 0.8 × 10 9 /L<br>*code: inclusion criterion: comparator >= -> < (the condition that excludes); eligibility criterion: timepoint any -> screening; unit read from the quote: xULN -> absolute 10^9/L* |
| `lymphocyte_eligibility` | lymphocyte count < 200 cells/μL -> interrupt_dosing | **no** | 55 | ALC < 200 cells/μL<br>*code: unit read from the quote: absolute -> absolute cells/μL* — Different timepoint: the rule applies at 'any', the field at 'screening'. |
| `platelet_eligibility` | platelet count < 100 10^9/L -> exclude (screening) | yes | 5 | platelet count ≥ 100 × 10 9 /L<br>*code: inclusion criterion: comparator >= -> < (the condition that excludes); eligibility criterion: timepoint any -> screening; unit read from the quote: xULN -> absolute 10^9/L* |
| `wbc_eligibility` | White blood cell count < 3.5 10^9/L -> exclude (screening) | yes | 5 | Adequate hematological function defined by white blood cell count ≥ 3.5 × 10 9 /L with absolute neutrophil count (ANC) ≥ 1.5 × 10 9 /L, lymp<br>*code: inclusion criterion: comparator >= -> < (the condition that excludes); eligibility criterion: timepoint any -> screening; unit read from the quote: absolute -> absolute 10^9/L* |

## 4. Consistency check

| field | status |
|---|---|
| `anc_eligibility` | matched |
| `anc_on_treatment` | matched |
| `bilirubin_eligibility` | matched |
| `hemoglobin_eligibility` | matched |
| `lymphocyte_eligibility` | matched |
| `platelet_eligibility` | matched |
| `wbc_eligibility` | matched |
| `alt_ast_eligibility` | ticket: rule_mismatch |
| `crcl_eligibility` | ticket: missing_in_protocol |
| `hba1c_exclusion` | ticket: missing_in_lab_feed |
| `liver_injury_stopping` | ticket: rule_mismatch |
| `alc_interruption` | ticket: rule_mismatch |

## 5. Tickets (5)

### `alt_ast_eligibility`: rule_mismatch

Protocol: ALT > 2 xULN -> exclude (screening); AST > 2 xULN -> exclude (screening)

Lab feed: ALT > 3 xULN -> exclude (screening); AST > 3 xULN -> exclude (screening)

- threshold: protocol `2 xULN` vs lab `3 xULN`
- threshold: protocol `2 xULN` vs lab `3 xULN`

### `crcl_eligibility`: missing_in_protocol

Protocol: estimated glomerular filtration rate < 30 mL/min/1.73m2 -> exclude (screening) [unverified]

Lab feed: Creatinine clearance < 30 mL/min -> exclude (screening)

- rule: protocol `None` vs lab `Creatinine clearance < 30 mL/min [screening] -> exclude`

### `hba1c_exclusion`: missing_in_lab_feed

Protocol: Hemoglobin A1c > 9 % -> exclude (screening)

Lab feed: none

- rule: protocol `Hemoglobin A1c > 9 % [screening] -> exclude` vs lab `None`

### `liver_injury_stopping`: rule_mismatch

Protocol: ALT > 8 xULN -> discontinue; AST > 8 xULN -> discontinue; ALT > 5 xULN -> discontinue; AST > 5 xULN -> discontinue; ALT > 3 xULN -> discontinue; AST > 3 xULN -> discontinue

Lab feed: ALT > 8 xULN -> discontinue; AST > 8 xULN -> discontinue; ALT > 5 xULN -> discontinue; for > 2 weeks; AST > 5 xULN -> discontinue; for > 2 weeks

- action_detail: protocol `None` vs lab `for > 2 weeks`
- action_detail: protocol `None` vs lab `for > 2 weeks`
- rule: protocol `ALT > 3 xULN [any] -> discontinue` vs lab `None`
- rule: protocol `AST > 3 xULN [any] -> discontinue` vs lab `None`

### `alc_interruption`: rule_mismatch

Protocol: absolute lymphocyte count < 200 cells/µL -> interrupt_dosing; absolute lymphocyte count > 500 cells/µL -> monitor

Lab feed: Absolute lymphocyte count < 200 cells/uL -> interrupt_dosing; re-initiate only when ALC > 500 cells/uL

- action_detail: protocol `None` vs lab `re-initiate only when ALC > 500 cells/uL`
- rule: protocol `absolute lymphocyte count > 500 cells/µL [any] -> monitor` vs lab `None`

## 6. Review decisions (demo)

- `alt_ast_eligibility`: use_protocol (ok)
- `crcl_eligibility`: bypass (ok)
- `hba1c_exclusion`: use_protocol (ok)
- `liver_injury_stopping`: use_protocol (ok)
- `alc_interruption`: use_protocol (ok)

## 7. Validated dataset

Summary: `{"matched": 7, "corrected": 4, "bypassed": 1, "total": 12}` (full file: validated_dataset.json)

## Timing

- total 300s, 17 LLM calls taking 298s
