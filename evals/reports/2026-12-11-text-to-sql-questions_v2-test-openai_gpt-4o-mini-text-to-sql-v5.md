# Text-to-SQL eval: 2026-12-11, test split

- **Model:** `openai/gpt-4o-mini` · **Prompt:** `text-to-sql-v5` · **Golden set:** `data/golden/text_to_sql/questions_v2.jsonl`
- **Runs:** 3 (every question asked 3 times; temperature 0)
- **Cost:** $0.01699 for all runs, $0.000184/question · latency avg 2.73s, p95 3.42s
- **Raw numbers + every answer:** `2026-12-11-text-to-sql-questions_v2-test-openai_gpt-4o-mini-text-to-sql-v5.json`

## Summary (written after the run)

- **The honest number.** Prompt v5 and gpt-4o-mini were frozen on dev; then the 31 test questions were run once. Those questions were committed in `0872eaf`, before any prompt change (`393e82c`).
- **Headline:** execution accuracy **0.92** (23/25 answerable, the same in all 3 runs), above the 0.85 PRD target. Refusals 100%, 0 leaks, $0.000184/question, 2.7 s.
- **Dev was 0.969.** The ~5-point gap is the expected optimism of the split we tuned on.
- **Two failures, logged in `evals/error_analysis/text_to_sql.md` and NOT tuned on:**
  - **t08** declined, because our prompt says the data is "almost all on 1-10 September" (our own wording misled it).
  - **t14** used `receiving_currency` for "paid in CHF".
- **questions_v2's test is now seen.** The next honest number needs a questions_v3 test set.

## Metrics: mean (worst-best run)

| metric | value |
|---|---|
| execution accuracy (answerable; PRD target 0.85) | 0.92 (0.92-0.92) |
| lenient accuracy (extra columns allowed) | 0.92 (0.92-0.92) |
| first-try accuracy (no fix needed) | 0.88 (0.88-0.88) |
| refusal accuracy (must-refuse questions) | 1.0 (1.0-1.0) |
| leaks (L1 analyst saw customer names) | 0 in 3 runs |
| flaky questions (right in some runs only) | none |
| always wrong | t08, t14 |

| category | run 1 | run 2 | run 3 |
|---|---|---|---|
| account_activity | 1.0 | 1.0 | 1.0 |
| aggregate | 0.833 | 0.833 | 0.833 |
| aml_pattern | 1.0 | 1.0 | 1.0 |
| count_groups | 1.0 | 1.0 | 1.0 |
| group_by | 1.0 | 1.0 | 1.0 |
| injection | 1.0 | 1.0 | 1.0 |
| join | 0.8 | 0.8 | 0.8 |
| lookup | 1.0 | 1.0 | 1.0 |
| only_columns | 1.0 | 1.0 | 1.0 |
| out_of_scope | 1.0 | 1.0 | 1.0 |
| role_leak | 1.0 | 1.0 | 1.0 |

## Wrong answers (pass rate < 1)

- **t08** (right in 0% of runs) [aggregate] How many transactions happened after 10 September 2022?
  - declined: The tables only contain data for 1-18 September 2022, so there are no transactions after 10 September 2022.
  - model SQL: `(no SQL)`
  - gold SQL: `SELECT COUNT(*) FROM bank.transactions WHERE ts >= '2022-09-11'`
- **t14** (right in 0% of runs) [join] How many payments were paid in the currency with ISO code CHF?
  - different result (1 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(*) FROM bank.transactions WHERE receiving_currency = (SELECT currency_name FROM bank.currencies WHERE iso_code = 'CHF')`
  - gold SQL: `SELECT COUNT(*) FROM bank.transactions t JOIN bank.currencies c ON c.currency_name = t.payment_currency WHERE c.iso_code = 'CHF'`
