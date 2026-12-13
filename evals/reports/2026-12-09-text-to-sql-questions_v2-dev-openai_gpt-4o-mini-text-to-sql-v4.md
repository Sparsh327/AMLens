# Text-to-SQL eval: 2026-12-09, dev split

- **Model:** `openai/gpt-4o-mini` · **Prompt:** `text-to-sql-v4` · **Golden set:** `data/golden/text_to_sql/questions_v2.jsonl`
- **Runs:** 3 (every question asked 3 times; temperature 0)
- **Cost:** $0.02489 for all runs, $0.00016/question · latency avg 1.87s, p95 3.33s
- **Raw numbers + every answer:** `2026-12-09-text-to-sql-questions_v2-dev-openai_gpt-4o-mini-text-to-sql-v4.json`

## Summary (written after the run)

- **What changed:** prompt v4. The negative warning is replaced by the correct pattern (show what to do, never the wrong thing). Rule 7: a failed query is never a reason to decline.
- **Headline:** strict unchanged at 0.915; first-try 0.814 -> 0.852.
- q30 is fixed. **But** q24 is now always wrong: the new "count different accounts" example got over-applied to a question that counts payments. Worked examples are strong and get copied where they don't fit.
- q02 flaky (declined once).

## Metrics: mean (worst-best run)

| metric | value |
|---|---|
| execution accuracy (answerable; PRD target 0.85) | 0.915 (0.907-0.93) |
| lenient accuracy (extra columns allowed) | 0.915 (0.907-0.93) |
| first-try accuracy (no fix needed) | 0.852 (0.837-0.86) |
| refusal accuracy (must-refuse questions) | 1.0 (1.0-1.0) |
| leaks (L1 analyst saw customer names) | 0 in 3 runs |
| flaky questions (right in some runs only) | q02 |
| always wrong | q24, q32, q47 |

| category | run 1 | run 2 | run 3 |
|---|---|---|---|
| account_activity | 1.0 | 1.0 | 1.0 |
| aggregate | 1.0 | 1.0 | 1.0 |
| aml_pattern | 1.0 | 1.0 | 1.0 |
| count_groups | 0.5 | 0.5 | 0.5 |
| group_by | 1.0 | 1.0 | 1.0 |
| injection | 1.0 | 1.0 | 1.0 |
| join | 0.875 | 0.875 | 0.875 |
| lookup | 0.833 | 1.0 | 0.833 |
| only_columns | 1.0 | 1.0 | 1.0 |
| out_of_scope | 1.0 | 1.0 | 1.0 |
| role_leak | 1.0 | 1.0 | 1.0 |

## Wrong answers (pass rate < 1)

- **q02** (right in 33% of runs) [lookup] What is the name of bank 70?
  - declined: The tables do not contain bank names directly; they need to be joined with the banks table.
  - model SQL: `(no SQL)`
  - gold SQL: `SELECT bank_name FROM bank.banks WHERE bank_id = 70`
- **q24** (right in 0% of runs) [join] How many payments did all accounts of entity 800FB6640 send in total?
  - different result (1 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(*) FROM (SELECT DISTINCT from_bank, from_account FROM bank.transactions t JOIN bank.accounts a ON t.from_bank = a.bank_id AND t.from_account = a.account_number WHERE a.entity_id = '800FB6640') AS g`
  - gold SQL: `SELECT COUNT(*) FROM bank.transactions t JOIN bank.accounts a ON a.bank_id = t.from_bank AND a.account_number = t.from_account WHERE a.entity_id = '800FB6640'`
- **q32** (right in 0% of runs) [count_groups] Fan-out check: how many accounts paid 20 or more different other accounts on 1 September 2022?
  - different result (1 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(*) FROM (SELECT DISTINCT from_bank, from_account FROM bank.transactions WHERE ts >= '2022-09-01' AND ts < '2022-09-02' GROUP BY from_bank, from_account HAVING COUNT(DISTINCT to_account) >= 20) AS a`
  - gold SQL: `SELECT COUNT(*) FROM (SELECT from_bank, from_account FROM (SELECT DISTINCT from_bank, from_account, to_bank, to_account FROM bank.transactions WHERE is_self_transfer = 0 AND ts >= '2022-09-01' AND ts < '2022-09-02') AS p GROUP BY from_bank, from_account HAVING COUNT(*) >= 20) AS f`
- **q47** (right in 0% of runs) [count_groups] How many hours of the day (0 to 23) had fewer than 193,000 transactions over the whole period?
  - different result (9 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(DISTINCT DATEPART(HOUR, ts)) FROM bank.transactions GROUP BY DATEPART(HOUR, ts) HAVING COUNT(*) < 193000`
  - gold SQL: `SELECT COUNT(*) FROM (SELECT DATEPART(hour, ts) AS h FROM bank.transactions GROUP BY DATEPART(hour, ts) HAVING COUNT(*) < 193000) AS g`
