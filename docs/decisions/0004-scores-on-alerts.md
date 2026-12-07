# ADR 0004: Risk scores and model alerts in the analyst queue

- **Status:** accepted
- **Date:** 2026-12-07
- **Evidence:** `evals/reports/2026-12-07-alert-queue.md`, `evals/error_analysis/scorer.md`
- **Code:** `src/amlens/modules/scoring/queue.py` (pure logic), `reasons.py` (SHAP), `service.py` (MLflow + Postgres), `scripts/score_alerts.py`

## Context
- ADR 0003 gave us a scorer that catches 64.8% of laundering vs the rules' 37.9% at the same workload.
- That number assumed the model *replaces* the rules. A bank can't do that: regulators expect rule-based monitoring, and every rule alert must be dispositioned.
- The agent (step ③) also needs a starting point for each alert: *why* is this one risky?

## Decisions

### 1. One queue: rule alerts + model alerts, ordered by risk
- **Rule alerts** get a score: the **highest** score of the account on any day the alert window touches (a fan-out window spans up to 4 days).
- **Model alerts** (`M1_RISK_SCORE`): each day, the top **N** account-days that no rule alert covers yet. When a rule alert already covers the account-day, the score goes on that alert instead of creating a duplicate.
- **Only rule alerts block model alerts.** If yesterday's M1 alerts counted as "covered", every re-run would pick the next 500. Verified: a second run over Sep 1–10 added 0 alerts.
- **Nothing is closed or dropped.** Analysts work the queue from the highest score (index `ix_alerts_queue`). The score sets priority only (CLAUDE.md rule 1).

**Options considered:**
- **(a) Model replaces the rules:** best recall at a fixed workload (64.8%). But it drops expected rule coverage, so rejected.
- **(b) Rules only, re-ranked by score:** no new alerts, so recall can't go up.
- **(c) Rules + top N model alerts: chosen.** Test recall 37.9% → 67.5% for +25% workload.

### 2. N = 500 model alerts a day, chosen on validation
Validation, every alert worked:

| Model alerts/day | Recall | Workload |
|---|---|---|
| 0 | 34.1% | 2,274/day |
| 250 | 59.4% | +11% |
| **500** | **64.4%** | **+22%** |
| 1,000 | 69.7% | +44% |

After 500, each extra 100 alerts a day buys about 1 point. The final number is a business decision about analyst headcount; `QueueConfig.model_alerts_per_day` makes it one setting.

### 3. Capacity is a total, not a daily cap
- Measured: rule alerts arrive in lumps. Over Sep 1–10 they range from 1,085 to 3,182 a day; R3 alone goes 903 → 2,057 → 524 over Sep 1–3.
- A strict "K a day" cap dropped the rules-only queue from 34.1% to 28.8% on validation. Busy days lost alerts, and quiet days wasted capacity.
- Real backlogs carry over, so the eval caps the total over the split.

### 4. Top 3 reasons per alert from SHAP, in plain words
- XGBoost splits each score into one contribution per feature (`pred_contribs`). The 3 largest positive ones are stored as `risk_reasons`, each with a sentence, e.g. "100% of payments by ACH".
- **They explain the model, not the truth.** The agent must check them against the transactions.
- **Alternative: global importance (gain).** It's the same for every alert, so it can't explain *this* alert. Rejected.

### 5. Schema: scores live on `alerts`; every run is audited in `score_runs`
- `alerts`: `risk_score`, `risk_day`, `risk_reasons` (JSONB), `score_run_id`.
- `run_id` is now nullable (model alerts have no rule run). The check `ck_alerts_source` requires `run_id` or `score_run_id`.
- `rules_version` was renamed to `detector_version` (it now holds `rules-v1` or `scorer-v1`). The rename was written by hand, because autogenerate drops and re-adds the column.
- `score_runs` records the model name, registry version, MLflow run id, features version and `QueueConfig` of every run.
- **Alternative: a separate `alert_scores` table** with history per model version. It's cleaner for model-risk audits, but every queue read needs a join. Deferred: the append-only audit log (F11) will record score changes.

### 6. Production loads the model by alias, and refuses a mismatch
- `scorer_model_uri` defaults to `models:/amlens-scorer@champion`. If nobody has promoted a version, scoring fails with a clear message instead of picking the newest one.
- A model whose training run says another `features_version` is refused (training/serving skew).

## What failed first
- **SHAP contributions didn't add up to the score:** XGBoost explains all *stored* trees (301), but early stopping predicts with 251. Fixed with `iteration_range`, plus a test.
- **The per-day capacity cap** (decision 3).
- **Suppressing model alerts on any rule-covered account-day hides a few high-risk days** whose rule alert lists other payments (validation 4, test 1). Tried two alternatives; both were within 1 point, so the simple rule stays (error analysis #5).

- **Unscored alerts stored the JSON value `null`, not SQL `NULL`,** so `WHERE risk_reasons IS NULL` missed all 5,412. SQLAlchemy's JSONB writes Python `None` as JSON null by default. Fixed with `JSONB(none_as_null=True)`.
- **A "reason" with contribution 0.000:** CI on Linux trained a slightly different test model, and its third reason was +0.0004, which rounds to 0. Only contributions ≥ 0.001 count now (`MIN_CONTRIBUTION`).

## Consequences and known gaps
- **80% of R2 fan-in alerts get no score:** the account only received money that day. They sort last. features-v2 adds receiver-side rows.
- **At the rules' workload, ranking alone (60.2%) loses to model-only (64.8%).** We pay for keeping every rule alert, and we report it.
- **Scores are inflated (not calibrated):** use them to rank, never show them as a probability.
- **Re-scoring overwrites** `risk_score` (`score_run_id` says which run). History waits for the audit log.
