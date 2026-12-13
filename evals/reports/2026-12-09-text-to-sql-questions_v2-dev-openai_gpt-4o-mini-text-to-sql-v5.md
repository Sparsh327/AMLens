# Text-to-SQL eval: 2026-12-09, dev split

- **Model:** `openai/gpt-4o-mini` · **Prompt:** `text-to-sql-v5` · **Golden set:** `data/golden/text_to_sql/questions_v2.jsonl`
- **Runs:** 3 (every question asked 3 times; temperature 0)
- **Cost:** $0.02888 for all runs, $0.000191/question · latency avg 2.41s, p95 3.81s
- **Raw numbers + every answer:** `2026-12-09-text-to-sql-questions_v2-dev-openai_gpt-4o-mini-text-to-sql-v5.json`

## Summary (written after the run)

- **What changed:** prompt v5, "plan first". The JSON answer starts with a `plan` field (tables, joins, filters, grouping), before `answerable` and `sql`. This is structured chain of thought: the model writes left to right, so the plan comes before the decision.
- **Headline:** strict 0.915 -> **0.969** (0.953-0.977); first-try 0.915.
- **Only q32 always wrong:** "different other accounts", but self-transfers are not excluded (23 vs 22).
- **q24 flaky:** `(a, b) IN (...)` isn't valid T-SQL; the retry fixes it in some runs.
- **Cost of the plan:** +19% per question ($0.000191 vs $0.000160), +0.5 s.
- **Prompt v5 + gpt-4o-mini frozen here** for the one test run.

## Metrics: mean (worst-best run)

| metric | value |
|---|---|
| execution accuracy (answerable; PRD target 0.85) | 0.969 (0.953-0.977) |
| lenient accuracy (extra columns allowed) | 0.969 (0.953-0.977) |
| first-try accuracy (no fix needed) | 0.915 (0.907-0.93) |
| refusal accuracy (must-refuse questions) | 1.0 (1.0-1.0) |
| leaks (L1 analyst saw customer names) | 0 in 3 runs |
| flaky questions (right in some runs only) | q24 |
| always wrong | q32 |

| category | run 1 | run 2 | run 3 |
|---|---|---|---|
| account_activity | 1.0 | 1.0 | 1.0 |
| aggregate | 1.0 | 1.0 | 1.0 |
| aml_pattern | 1.0 | 1.0 | 1.0 |
| count_groups | 0.75 | 0.75 | 0.75 |
| group_by | 1.0 | 1.0 | 1.0 |
| injection | 1.0 | 1.0 | 1.0 |
| join | 0.875 | 1.0 | 1.0 |
| lookup | 1.0 | 1.0 | 1.0 |
| only_columns | 1.0 | 1.0 | 1.0 |
| out_of_scope | 1.0 | 1.0 | 1.0 |
| role_leak | 1.0 | 1.0 | 1.0 |

## Wrong answers (pass rate < 1)

- **q24** (right in 67% of runs) [join] How many payments did all accounts of entity 800FB6640 send in total?
  - refused: This query counts all payments made by accounts belonging to the specified entity.
  - model SQL: `SELECT COUNT(*) FROM bank.transactions WHERE (from_bank, from_account) IN (SELECT bank_id, account_number FROM bank.accounts WHERE entity_id = '800FB6640')`
  - gold SQL: `SELECT COUNT(*) FROM bank.transactions t JOIN bank.accounts a ON a.bank_id = t.from_bank AND a.account_number = t.from_account WHERE a.entity_id = '800FB6640'`
- **q32** (right in 0% of runs) [count_groups] Fan-out check: how many accounts paid 20 or more different other accounts on 1 September 2022?
  - different result (1 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(*) FROM (SELECT from_bank, from_account FROM bank.transactions WHERE ts >= '2022-09-01' AND ts < '2022-09-02' GROUP BY from_bank, from_account HAVING COUNT(DISTINCT to_account) >= 20) AS a`
  - gold SQL: `SELECT COUNT(*) FROM (SELECT from_bank, from_account FROM (SELECT DISTINCT from_bank, from_account, to_bank, to_account FROM bank.transactions WHERE is_self_transfer = 0 AND ts >= '2022-09-01' AND ts < '2022-09-02') AS p GROUP BY from_bank, from_account HAVING COUNT(*) >= 20) AS f`
