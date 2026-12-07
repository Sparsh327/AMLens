# ADR 0005: CI eval gate on a committed data sample

- **Status:** accepted
- **Date:** 2026-12-07
- **Code:** `evals/ci_gate.py`, `evals/configs/ci_gate.json`, `scripts/make_ci_sample.py`, `tests/test_features_golden.py`, `.github/workflows/ci.yml`

## Context
- CLAUDE.md §7 and PRD F14: CI runs a small eval subset on every PR, and a drop below threshold fails the build.
- The full evals need the MS SQL warehouse (4.5M rows) and MLflow. CI (GitHub Actions) has neither.

## Decision
- **A small, seeded sample is committed** (`data/golden/ci_sample/`, 0.8 MB): 600 accounts that sent laundering + 600 normal accounts, and **every** payment they sent or received. So their features and rule alerts are exactly what they are on the full data.
- **The gate re-measures with the production code** on the fixed splits:
  - rules recall
  - scorer PR-AUC
  - scorer recall at 50 alerts/day

  It trains XGBoost from scratch on the sample (about 2 s).
- **Thresholds live in `evals/configs/ci_gate.json`,** each with the value measured when it was set. The slack:
  - rules: 0.01 (deterministic)
  - XGBoost: about 0.03 (results can differ slightly between macOS and Linux)
- **features-v1 is frozen by a snapshot test:** any change to a feature value fails `test_features_golden.py`, unless `FEATURES_VERSION` is bumped and the scorer retrained.
- **Checked that it catches regressions:**
  - zeroing the payment-format features drops PR-AUC 0.79 → 0.67
  - doubling the R1 threshold drops rules recall 0.139 → 0.018

  Both fail the gate.

## Options considered
- **(a) Commit the trained model and evaluate it in CI:** it tests a frozen artifact, not the code. A broken `features.py` would still pass if the model file didn't change.
- **(b) Run CI against a warehouse container:** loading 4.5M rows takes minutes per PR, and the raw data can't go in the repo.
- **(c) Sample + retrain in CI: chosen.** It tests the whole code path (rules, features, training, scoring) in seconds.

## First CI run (2026-12-07)
| Metric | macOS (measured) | Linux CI | Gate min |
|---|---|---|---|
| rules recall | 0.1394 | 0.1394 | 0.13 |
| scorer PR-AUC | 0.7893 | 0.7798 | 0.76 |
| scorer recall @50/day | 0.5879 | 0.5939 | 0.55 |

The rules are identical across platforms. XGBoost differs by about 0.01, so the 0.03 slack is needed, and enough.

## Consequences
- **The sample is not representative:** it leaves out busy accounts (> 300 payments), and half of it is launderers. Its numbers (rules 13.9%, PR-AUC 0.79) are never quoted as results.
- **The sample is synthetic IBM data,** shared under the dataset's license (see the sample README).
- **The gate only catches drops.** A leak (e.g. a feature looking into the future) would *raise* the metrics; `test_no_leakage` guards that.
- **LLM components will add their own golden subsets to this gate** (text-to-SQL questions, retrieval queries).
