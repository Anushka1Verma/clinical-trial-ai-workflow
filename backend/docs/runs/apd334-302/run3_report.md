# Phase 1 run: Prot_000.pdf

- LLM: `qwen3:8b` at `http://localhost:11434`

## 1. Field spec drafted by the LLM

| key | parameter | template | location |
|---|---|---|---|
| `alt_liver_injury_stop` | ALT | crf | CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.1 Liver test monitoring |
| `platelets_screening_exclusion` | Platelet count | crf | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.1 Hematology > Table 2, row 5 |
| `creatinine_clearance_screening_exclusion` | Creatinine clearance | crf | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 4 |
| `total_bilirubin_screening_exclusion` | Total bilirubin | crf | CRF > Case Report Form Template > 3 Eligibility laboratory checks (Screening) > 3.2 Chemistry > Table 3, row 2 |
| `anc_treatment_limit` | ANC | crf | CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 1; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 2 |
| `alc_treatment_limit` | ALC | crf | CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 1; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 3 |
| `low_lymphocyte_count` | ALC | both | SAP > Statistical Analysis Plan Template > 9 Safety analyses > 9.4 Laboratory data > Table 1, row 2; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 3 |
| `potential_drug_induced_liver_injury` | ALT/AST | both | SAP > Statistical Analysis Plan Template > 9 Safety analyses > 9.4 Laboratory data > Table 1, row 3; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.1 Liver test monitoring |
| `low_neutrophil_count` | ANC | both | SAP > Statistical Analysis Plan Template > 9 Safety analyses > 9.4 Laboratory data > Table 1, row 4; CRF > Case Report Form Template > 5 On-treatment laboratory safety > 5.2 Neutrophil and lymphocyte monitoring > Table 4, row 2 |

Reviewer replaced the draft with the reviewed spec (12 fields; see field_spec_reviewed.json).
Reviewed fields whose parameter the draft did not have: wbc_eligibility, anc_eligibility, lymphocyte_eligibility, hemoglobin_eligibility, hba1c_exclusion, anc_on_treatment, alc_interruption.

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

- total 142s, 13 LLM calls taking 141s
