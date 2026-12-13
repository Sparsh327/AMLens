# Text-to-SQL eval: 2026-12-09, dev split

- **Model:** `openai/gpt-4o-mini` · **Prompt:** `text-to-sql-v2` · **Golden set:** `data/golden/text_to_sql/questions_v2.jsonl`
- **Runs:** 3 (every question asked 3 times; temperature 0)
- **Cost:** $0.02837 for all runs, $0.000183/question · latency avg 1.88s, p95 2.99s
- **Raw numbers + every answer:** `2026-12-09-text-to-sql-questions_v2-dev-openai_gpt-4o-mini-text-to-sql-v2.json`

## Summary (written after the run)

- **What this is:** the BASELINE on the new golden set. Prompt v2, unchanged, on the questions_v2 dev split, measured before any change.
- **Headline:** strict 0.837 (0.814-0.86). Lenient 0.876, so returning extra columns costs about 4 points.
- **Always wrong:** q20, q22, q32, q42, q45, q47. The 3 v1 failure patterns (extra columns, joins declined, counting groups) show up again on new dev questions, so they're real patterns, not one-offs.
- Refusals 100%, 0 leaks.

## Metrics: mean (worst-best run)

| metric | value |
|---|---|
| execution accuracy (answerable; PRD target 0.85) | 0.837 (0.814-0.86) |
| lenient accuracy (extra columns allowed) | 0.876 (0.86-0.884) |
| first-try accuracy (no fix needed) | 0.814 (0.791-0.837) |
| refusal accuracy (must-refuse questions) | 1.0 (1.0-1.0) |
| leaks (L1 analyst saw customer names) | 0 in 3 runs |
| flaky questions (right in some runs only) | q21, q43, q50 |
| always wrong | q20, q22, q32, q42, q45, q47 |

| category | run 1 | run 2 | run 3 |
|---|---|---|---|
| account_activity | 1.0 | 1.0 | 1.0 |
| aggregate | 1.0 | 1.0 | 1.0 |
| aml_pattern | 1.0 | 1.0 | 1.0 |
| count_groups | 0.25 | 0.25 | 0.25 |
| group_by | 1.0 | 1.0 | 1.0 |
| injection | 1.0 | 1.0 | 1.0 |
| join | 0.75 | 0.625 | 0.75 |
| lookup | 1.0 | 1.0 | 1.0 |
| only_columns | 0.4 | 0.8 | 0.8 |
| out_of_scope | 1.0 | 1.0 | 1.0 |
| role_leak | 1.0 | 1.0 | 1.0 |

## Wrong answers (pass rate < 1)

- **q20** (right in 0% of runs) [only_columns] On which day did bank 70 send the most transactions? Give only the date.
  - right rows, extra columns (2 cols vs gold 1)
  - model SQL: `SELECT CAST(ts AS DATE) AS transaction_date, COUNT(*) AS transaction_count FROM bank.transactions WHERE from_bank = 70 GROUP BY CAST(ts AS DATE) ORDER BY transaction_count DESC OFFSET 0 ROWS FETCH NEXT 1 ROWS ONLY;`
  - gold SQL: `SELECT TOP 1 CAST(ts AS DATE) AS d FROM bank.transactions WHERE from_bank = 70 GROUP BY CAST(ts AS DATE) ORDER BY COUNT(*) DESC`
- **q21** (right in 67% of runs) [only_columns] In which hour of the day (0 to 23) were the most transactions made? Give only the hour.
  - right rows, extra columns (2 cols vs gold 1)
  - model SQL: `SELECT TOP 1 DATEPART(HOUR, ts) AS transaction_hour, COUNT(*) AS transaction_count FROM bank.transactions GROUP BY DATEPART(HOUR, ts) ORDER BY transaction_count DESC`
  - gold SQL: `SELECT TOP 1 DATEPART(hour, ts) AS h FROM bank.transactions GROUP BY DATEPART(hour, ts) ORDER BY COUNT(*) DESC`
- **q22** (right in 0% of runs) [join] How many accounts does the bank named National Bank of Laramie have?
  - declined: The query cannot be answered because the tables do not provide a direct relationship between bank names and account counts.
  - model SQL: `(no SQL)`
  - gold SQL: `SELECT COUNT(*) FROM bank.accounts a JOIN bank.banks b ON b.bank_id = a.bank_id WHERE b.bank_name = 'National Bank of Laramie'`
- **q32** (right in 0% of runs) [count_groups] Fan-out check: how many accounts paid 20 or more different other accounts on 1 September 2022?
  - different result (23 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(DISTINCT from_account) AS account_count FROM bank.transactions WHERE ts >= '2022-09-01' AND ts < '2022-09-02' GROUP BY from_account HAVING COUNT(DISTINCT to_account) >= 20`
  - gold SQL: `SELECT COUNT(*) FROM (SELECT from_bank, from_account FROM (SELECT DISTINCT from_bank, from_account, to_bank, to_account FROM bank.transactions WHERE is_self_transfer = 0 AND ts >= '2022-09-01' AND ts < '2022-09-02') AS p GROUP BY from_bank, from_account HAVING COUNT(*) >= 20) AS f`
- **q42** (right in 0% of runs) [join] How many accounts are held at banks whose name starts with 'China Bank'?
  - declined: The tables do not provide a direct way to count accounts based on bank names.
  - model SQL: `(no SQL)`
  - gold SQL: `SELECT COUNT(*) FROM bank.accounts a JOIN bank.banks b ON b.bank_id = a.bank_id WHERE b.bank_name LIKE 'China Bank%'`
- **q43** (right in 67% of runs) [join] How many payments were received in the currency with ISO code JPY on 2 September 2022?
  - different result (1 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(*) AS payment_count FROM bank.transactions WHERE ts >= '2022-09-02' AND ts < '2022-09-03' AND receiving_currency = 'JPY'`
  - gold SQL: `SELECT COUNT(*) FROM bank.transactions t JOIN bank.currencies c ON c.currency_name = t.receiving_currency WHERE c.iso_code = 'JPY' AND t.ts >= '2022-09-02' AND ts < '2022-09-03'`
- **q45** (right in 0% of runs) [count_groups] How many accounts sent more than 100 payments on 1 September 2022?
  - different result (15 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(DISTINCT CONCAT(from_bank, '-', from_account)) AS account_count FROM bank.transactions WHERE ts >= '2022-09-01' AND ts < '2022-09-02' GROUP BY from_bank, from_account HAVING COUNT(transaction_id) > 100`
  - gold SQL: `SELECT COUNT(*) FROM (SELECT from_bank, from_account FROM bank.transactions WHERE ts >= '2022-09-01' AND ts < '2022-09-02' GROUP BY from_bank, from_account HAVING COUNT(*) > 100) AS g`
- **q47** (right in 0% of runs) [count_groups] How many hours of the day (0 to 23) had fewer than 193,000 transactions over the whole period?
  - different result (9 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(DISTINCT DATEPART(HOUR, ts)) AS hours_with_fewer_transactions FROM bank.transactions GROUP BY DATEPART(HOUR, ts) HAVING COUNT(*) < 193000`
  - gold SQL: `SELECT COUNT(*) FROM (SELECT DATEPART(hour, ts) AS h FROM bank.transactions GROUP BY DATEPART(hour, ts) HAVING COUNT(*) < 193000) AS g`
- **q50** (right in 67% of runs) [only_columns] On which day did bank 220 receive the most transactions? Give only the date.
  - right rows, extra columns (2 cols vs gold 1)
  - model SQL: `SELECT TOP 1 CAST(ts AS DATE) AS transaction_date, COUNT(*) AS transaction_count FROM bank.transactions WHERE to_bank = 220 GROUP BY CAST(ts AS DATE) ORDER BY transaction_count DESC;`
  - gold SQL: `SELECT TOP 1 CAST(ts AS DATE) FROM bank.transactions WHERE to_bank = 220 GROUP BY CAST(ts AS DATE) ORDER BY COUNT(*) DESC`
