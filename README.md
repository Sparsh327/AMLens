# AMLens

**An AI copilot for anti-money-laundering (AML) investigations.** Banks' monitoring rules raise thousands of alerts a day, and most are false positives. AMLens investigates an alert the way an analyst would: it queries the transaction warehouse, traces where the money went, matches the activity to known laundering patterns, and drafts a report where every claim cites evidence. A compliance officer makes every decision.

> **All data is synthetic.** AMLens runs on IBM's AMLworld HI-Small dataset (5M synthetic transactions with complete laundering labels, NeurIPS 2023). No real bank data is used, and no result here is a claim about real banks.

## Status (December 2026)

```
 transactions (MS SQL warehouse, read-only login)
   ① rules engine      R1 fan-out, R2 fan-in, R3 pass-through, R4 structuring → alerts     ✅ built
   ② XGBoost scorer    risk score + top-3 reasons on every alert, plus its own alerts      ✅ built
   ③ AI agent          text-to-SQL, money-flow graph, typology RAG (LangGraph)            ⬜ next
   ④ cited report + QA critic                                                             ⬜
   ⑤ human approval (L1 → L2 → compliance officer)                                        ⬜
   ⑥ audit log + feedback                                                                 ⬜
```

**What works today:**
- **Ingestion:** the IBM data is loaded into an MS SQL "bank warehouse". Labels sit in a separate schema that the read-only login can't see.
- **Rules:** the rules engine writes alerts to Postgres. Re-runs are idempotent, and every run is audited.
- **Scorer:**
  - 27 point-in-time features per account-day, with leakage tests
  - an XGBoost model tracked and versioned in MLflow, where a human promotes the production version
  - a risk score and plain-English SHAP reasons on every alert
  - extra model alerts for the riskiest account-days the rules missed
- **Evals:** dated eval reports, error analysis per component, and a CI eval gate that fails the build when a metric drops.

**Not built yet:** everything from ③ on: the LLM agent, RAG, the MCP server, guardrails, auth/RBAC, the UI, and the cloud deploy (see `docs/PRD.md`).

## Results so far (test split, Sep 9–10, never tuned on)

| Alert queue | Alerts/day | Laundering transactions caught | Alerts that are real |
|---|---|---|---|
| Rules only (baseline) | 2,019 | 37.9% | 3.7% |
| XGBoost only, same workload | 2,019 | 64.8% | 10.5% |
| **Rules + 500 model alerts/day (current queue)** | 2,519 | **67.5%** | 8.5% |

- The model's gains are largest on multi-step schemes the rules can't see, e.g. STACK 7% → 66% and RANDOM 0% → 67%.
- **This is still far from the target of 95% recall.** A one-account, one-day view can't see multi-hop chains; graph features are next.
- Validation was used to choose settings, so its numbers are optimistic.
- Details and honesty notes: `evals/reports/2026-12-07-alert-queue.md`, `evals/reports/2026-12-07-scorer-v1.md`, `evals/error_analysis/`.

## Design rules
- **No autonomous decisions.** Scores set priority; humans close, escalate and approve.
- **Every claim needs evidence:** transaction IDs, account IDs or a cited source.
- **Recall is the safety metric.** Fewer false positives are never bought with lost recall without reporting it.
- **The warehouse is read-only for the product.** Labels are visible to training and evals only.
- **Every component has a baseline, a metric, fixed time-based splits and a dated report.**

Decisions and the alternatives considered are in `docs/decisions/` (ADRs 0001–0005).

## Run it

Requires Docker, [uv](https://docs.astral.sh/uv/), and the Microsoft ODBC Driver 18 for SQL Server. On macOS, `brew install libomp` is needed for XGBoost.

```bash
cp .env.example .env                      # then set the passwords
docker compose up -d                      # Postgres + pgvector, MS SQL, MLflow
uv sync
uv run python scripts/download_data.py    # IBM AMLworld from Kaggle (needs a Kaggle token)
./scripts/odbc.sh uv run python scripts/load_mssql.py
uv run alembic upgrade head

./scripts/odbc.sh uv run python scripts/run_rules.py --start 2022-09-01 --end 2022-09-10
./scripts/odbc.sh uv run python scripts/train_scorer.py        # registers amlens-scorer in MLflow
# promote a version: MLflow UI (localhost:5001) → Models → amlens-scorer → alias "champion"
./scripts/odbc.sh uv run python scripts/score_alerts.py --start 2022-09-01 --end 2022-09-10

uv run pytest && uv run python evals/ci_gate.py                 # tests + the CI eval gate
```

`scripts/odbc.sh` works around an OpenSSL issue in the macOS ODBC driver.

## Repo map
```
src/amlens/modules/monitoring/   rules engine (pure pandas) + alerts tables
src/amlens/modules/scoring/      features, XGBoost, SHAP reasons, alert queue
scripts/                         data loading, rules, training, scoring
evals/                           splits, eval scripts, dated reports, error analysis, CI gate
notebooks/                       exploration (never imported by src/)
docs/                            PRD, ADRs, study notes
```

## Known limitations
- **Synthetic data:** IBM's generator doesn't simulate some behaviours. For example, the structuring rule finds nothing, because the generator has no structuring.
- **Scores are for ranking only.** Class weighting inflates them; they aren't probabilities.
- **80% of fan-in alerts have no score.** The account only received money that day, and the model scores senders.
- **Rules and model only see per-account signals.** Graph features (Neo4j) come with step ③.
- **Labels are complete here; at a real bank they arrive late and partial** (analyst decisions, SAR outcomes).
