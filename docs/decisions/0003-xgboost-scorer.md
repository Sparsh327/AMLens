# ADR 0003: XGBoost risk scorer

- **Status:** accepted
- **Date:** 2026-12-07
- **Evidence:** `notebooks/04_scoring_features.ipynb`, `notebooks/05_train_scorer.ipynb`, `evals/reports/2026-12-07-scorer-v1.md`

## Context
The rules (ADR 0002) catch 37.9% of laundering transactions at ~2,000 alerts a day, and only 3.7% of their alerts are real. Analysts work the queue in no particular order. PRD F3 asks for a classical ML scorer:
- it gives every account a risk score, so the queue can be worked highest risk first
- it serves as the ML baseline the agents are compared against

The score sets **priority only**. It never closes or escalates anything (CLAUDE.md rule 1).

## Decisions

### 1. What one row is: a sender account on one day, scored at the end of the day
**Options considered:**
- **(a) One transaction:** laundering is a behaviour of an account, not a property of one payment, and alerts are per account.
- **(b) One account over the whole period:** there's no time dimension, so it can't run daily.
- **(c) One sender account-day:** matches how alerts are worked, runs every night, and every laundering payment has exactly one sender.

**Chosen: (c).** The label is 1 if **any** payment the account sent that day is laundering (the same "any" rule as R1). That gives 1.29M rows for Sep 1–10, 0.27% positive.

### 2. Features: 27 point-in-time numbers, with the rules included
- Five groups:
  - what was sent today
  - payment formats
  - currencies and the structuring band
  - money in today
  - the last 4 days
- Plus `hours_since_inflow` and `flow_ratio`.
- The rules R1, R2 and R4 enter as 0/1 flags with the rules-v1 thresholds. The model gets the expert knowledge **and** the numbers behind it.
- **No R3 flag:** R3 looks 48 h *forward*, which would leak the future. `hours_since_inflow` (looking backward) and `flow_ratio` replace it.
- **No IDs** (bank, account): the model would memorise "bank 70 = bad" instead of learning behaviour.
- **Point-in-time rule:** the row for day d uses data up to 23:59 on day d only. The leakage test is a unit test (`tests/test_scoring_features.py::test_no_leakage`).

### 3. Model: XGBoost, with logistic regression as the simple baseline
| Model | Validation PR-AUC | Validation recall at 2,274 alerts/day |
|---|---|---|
| Logistic regression (imputer + log1p + scaler, balanced) | 0.188 | 59.9% |
| **XGBoost** | **0.383** | **70.6%** |

**Alternatives:**
- **LightGBM / CatBoost:** similar accuracy on this kind of data. XGBoost is the most widely known and is enough here.
- **Neural networks:** no advantage on tabular data of this size, and harder to explain.
- **Graph neural networks:** the multi-hop patterns (STACK, CYCLE) need graph information. That comes in Week 2, as graph features added to this same model.

**Class imbalance:** we weight the rare class (`scale_pos_weight` ≈ 395) instead of resampling (e.g. SMOTE). It's simpler, and it doesn't invent synthetic rows.

### 4. Metric: recall at the rules' workload, plus PR-AUC
- Accuracy is useless at 0.27% positives: "never laundering" scores 99.7%.
- ROC-AUC looks great even for weak rankings (note 02: 0.91 ROC vs 0.13 PR on the same scores).
- **Main comparison:** give the model the **same number of alerts per day as the rules**, then compare transaction recall. It answers the business question directly: *"same analyst workload, how much more laundering do we find?"*
- **PR-AUC** is the threshold-free secondary metric.

### 5. The same code for training and production
The notebook code moved into `src/amlens/modules/scoring/`:
- `features.py`: pure pandas
- `scorer.py`: train, predict, the capacity metric
- `warehouse.py`: the read-only login, plus `payment_format`, which the rules query doesn't fetch

The training script builds its table with exactly the code that will score new days.

**Verified:**
- The warehouse-built table is **identical** to the notebook's `features-v1.parquet` (1,291,593 × 27).
- The script reproduces the notebook's 251 trees and metrics exactly.

### 6. Versioning and promotion: MLflow registry, a human promotes
- Every training run logs:
  - its settings (`ScorerConfig`, frozen and versioned like `RulesConfig`)
  - the features and dataset versions
  - the git commit
  - its metrics
  - the model with its input signature

  It then registers a new version of `amlens-scorer`.
- **Promotion to production (alias `champion`) is a human decision in the MLflow UI**, never automatic. This follows the model-risk practice of an independent review before a model is used (SR 11-7).

## What failed first
- **MLflow's file store** is deprecated in 3.x ("maintenance mode"), so we moved to the tracking server, or sqlite for throwaway runs.
- **MLflow client/server mismatch:** pandas 3 needs a 3.x client, and the 2.x server image rejected its calls. We upgraded the server image to v3.18.0 and ran `mlflow db upgrade`.
- **XGBoost wouldn't load on macOS** until `brew install libomp` (OpenMP runtime).
- **An R3 pass-through flag** was the obvious feature, but it's computed from the next 48 hours, so it was dropped as leakage.
- **A first unit test** asserted "laundering scores ≥ 0.5 higher". It failed: with few trees and class weighting, the scores sit near 0.5. What matters is the **ranking**, so the test checks PR-AUC instead.

## Consequences and known gaps
- Scores aren't attached to alerts yet. The next step adds model alerts (the top N account-days per day) and scores plus top reasons (SHAP) on rule alerts, for the agent.
- There's no recall per typology and no error analysis for the model yet.
- Retraining cadence, drift monitoring and threshold review are for later (PRD model-risk role).
- The labels are synthetic (IBM AMLworld). Real labels come late and incomplete, from analyst decisions and SAR outcomes.
