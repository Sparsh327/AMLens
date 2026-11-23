# ADR 0002: Rules engine design and evaluation splits

- **Status:** accepted
- **Date:** 2026-11-23
- **Evidence:** `notebooks/02_rules_fan_out.ipynb`, `notebooks/03_rules_more.ipynb`, `evals/reports/2026-11-23-rules-baseline.md`

## Context
The rules engine (PRD F2) is the first detection layer. It turns warehouse transactions into **alerts** that analysts, and later the AI agents, investigate. It must:
- be deterministic and explainable
- never read labels
- run repeatedly without creating duplicates
- be measurable against a fixed baseline

## Decisions

### 1. Where the rules run: pandas batch over a warehouse extract
**Options considered:**
- **(a) SQL inside the warehouse:** uses the indexes and moves no data. But SQL Server has no `COUNT(DISTINCT)` window function, so rolling distinct counts become a self-join per day, and `merge_asof`-style "next outflow" becomes a per-row `OUTER APPLY` (millions of index seeks).
- **(b) pandas batch:** load the period with the read-only login and run pure functions. The same code is used in the notebooks, the tests and the evals.
- **(c) Streaming** (Kafka/Flink): realistic for real-time monitoring, but out of scope (PRD F17, stretch).

**Chosen: (b).** 10 days (4.5M rows) take ~20 s to load and ~8 s to evaluate. The rules are pure functions (`rules.py`), so they're unit-tested without a database, and the eval runs exactly the production code. Revisit if the period grows past memory: process per day with look-back, or push the aggregations into SQL.

### 2. Rules and thresholds (rules-v1)
All thresholds live in one frozen, versioned `RulesConfig`. Changing a value means bumping `version`, and every alert stores the version.

| Rule | Logic | Why this setting |
|---|---|---|
| R1 fan-out | ≥ 10 distinct receivers in a rolling 4-day window | FAN-OUT schemes span ~4 days (a 1-day window caught 8% of them, 4 days catches 56%) |
| R2 fan-in | ≥ 5 distinct senders in 1 day | Best precision/volume trade-off (676 alerts/day, 6.4%) |
| R3 pass-through | Next outflow within 48 h forwards 95–100% of an inflow | Median laundering dwell time is 24 h, and 75% leave within 48 h |
| R4 structuring | ≥ 2 USD payments in [9,000, 10,000) in 1 day | A legal expectation (CTR limit). No signal in this data, kept and documented |

Counterparties are (bank, account), never the account number alone (ADR 0001 decision 2). Self-transfers are excluded.

### 3. Overlapping windows become one alert (an episode)
A rolling window fires on several consecutive days for one scheme.
- **What failed first:** suppressing the repeats. It cut the alerts but lost ~9% of fan-out coverage, because the later days of a scheme were hidden.
- **Decision:** merge one account's overlapping windows into one alert that spans all of them. Result: 10,742 → 2,456 fan-out alerts with full coverage.

### 4. Alert storage (Postgres)
- `rule_runs` stores what ran, with the full config (audit).
- `alerts` stores one row per fired rule, per account and window: metric, `n_transactions`, evidence transaction ids, and status (open / closed_false_positive / escalated, set by humans only).
- **Evidence ids are capped at 1,000 per alert.** A bank-70 account has up to 168,672 transactions in one alert. `n_transactions` always holds the true count, `evidence_truncated` flags the cap, and the full set can be re-derived from the warehouse.
- **Idempotent:** unique key (rule, version, account, window_start) with `ON CONFLICT DO NOTHING`. Re-running a range adds 0 alerts.
  - **Known gap:** a shorter, overlapping range can create near-duplicates (error analysis #7). The next iteration extends open alerts.

### 5. Evaluation splits: time-based, fixed
| Split | Days | Laundering tx |
|---|---|---|
| train | Sep 1–6 | 2,530 |
| validation | Sep 7–8 | 1,036 |
| test | Sep 9–10 | 956 |

- **Why time-based, not random:** schemes span days. A random split puts hops of the same scheme in both train and test (leakage), and it doesn't mimic deployment, where you train on the past and score the future.
- Defined once in `evals/splits.py`.
- **Not perfectly clean:** rules-v1 thresholds were chosen on all of Sep 1–10 before this split existed, which is stated in the baseline report. From now on, tune on train/validation only.

## Consequences
- **Baseline (test):** 37.9% transaction recall, ~2,000 alerts/day, 3.7% alert precision. Every later component is compared to this.
- The rules never touch labels. Evals read labels with a separate (admin) connection.
- **Open items:**
  - alert extension across runs
  - high-volume account segmentation
  - a better pass-through rule
  - the PRD's "high-risk corridors" rule (not built yet)
