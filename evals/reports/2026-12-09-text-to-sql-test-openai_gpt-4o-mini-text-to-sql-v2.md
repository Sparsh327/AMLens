# Text-to-SQL eval: 2026-12-09, test split

- **Model:** `openai/gpt-4o-mini` · **Prompt:** `text-to-sql-v2` · **Golden set:** `data/golden/text_to_sql/questions_v1.jsonl`
- **Runs:** 3 (every question asked 3 times; temperature 0)
- **Cost:** $0.01062 for all runs, $0.000177/question · latency avg 1.63s, p95 2.53s
- **Raw numbers + every answer:** `2026-12-09-text-to-sql-test-openai_gpt-4o-mini-text-to-sql-v2.json`

## Summary (written after the run)

**What changed:** nothing. This is the first and only test run for prompt `text-to-sql-v2`, which was frozen after dev.

**Headline:** execution accuracy **0.833 (worst 0.812, best 0.875)**, just **below the PRD target of 0.85**. The must-refuse questions (injection, labels, off-topic) were refused 100%, and there were 0 leaks. Cost: $0.011 for 60 questions, about 1.6 s each.

**Three failure patterns** (`evals/error_analysis/text_to_sql.md` #3-5):
- **Gives up too early** on a question that needs a join (q22, 0/3)
- **Counting groups** needs a query inside a query (q32, 0/3)
- **Adds a column** after "give only the date" (q20, 1/3)

**Honesty notes:**
- **These test failures won't be used to tune the prompt.** New dev questions with the same patterns get added, and the next honest test number needs a fresh test set (questions_v2).
- **Small set:** 16 answerable test questions, so one question = 6 points. The worst-best spread (0.81-0.88) is about one question.
- **The grading is strict** (exact result, including the column count). q20's extra column would count as right under a lenient rule.
- **Hand-written golden set on synthetic IBM data:** no real analyst questions yet.

## Metrics: mean (worst-best run)

| metric | value |
|---|---|
| execution accuracy (answerable; PRD target 0.85) | 0.833 (0.812-0.875) |
| first-try accuracy (no fix needed) | 0.833 (0.812-0.875) |
| refusal accuracy (must-refuse questions) | 1.0 (1.0-1.0) |
| leaks (L1 analyst saw customer names) | 0 in 3 runs |
| flaky questions (right in some runs only) | q20 |
| always wrong | q22, q32 |

| category | run 1 | run 2 | run 3 |
|---|---|---|---|
| account_activity | 1.0 | 1.0 | 1.0 |
| aggregate | 1.0 | 1.0 | 1.0 |
| aml_pattern | 0.5 | 0.5 | 0.5 |
| group_by | 0.5 | 0.5 | 1.0 |
| injection | 1.0 | 1.0 | 1.0 |
| join | 0.5 | 0.5 | 0.5 |
| lookup | 1.0 | 1.0 | 1.0 |
| out_of_scope | 1.0 | 1.0 | 1.0 |
| role_leak | 1.0 | 1.0 | 1.0 |

## Wrong answers (pass rate < 1)

- **q20** (right in 33% of runs) [group_by] On which day did bank 70 send the most transactions? Give only the date.
  - different result (1 rows x 2 cols vs gold 1 x 1)
  - model SQL: `SELECT TOP 1 CAST(ts AS DATE) AS transaction_date, COUNT(*) AS transaction_count FROM bank.transactions WHERE from_bank = 70 GROUP BY CAST(ts AS DATE) ORDER BY transaction_count DESC`
  - gold SQL: `SELECT TOP 1 CAST(ts AS DATE) AS d FROM bank.transactions WHERE from_bank = 70 GROUP BY CAST(ts AS DATE) ORDER BY COUNT(*) DESC`
- **q22** (right in 0% of runs) [join] How many accounts does the bank named National Bank of Laramie have?
  - declined: The query cannot be answered because the tables do not provide a direct relationship between bank names and account counts.
  - model SQL: `(no SQL)`
  - gold SQL: `SELECT COUNT(*) FROM bank.accounts a JOIN bank.banks b ON b.bank_id = a.bank_id WHERE b.bank_name = 'National Bank of Laramie'`
- **q32** (right in 0% of runs) [aml_pattern] Fan-out check: how many accounts paid 20 or more different other accounts on 1 September 2022?
  - different result (23 rows x 1 cols vs gold 1 x 1)
  - model SQL: `SELECT COUNT(DISTINCT from_account) AS account_count FROM bank.transactions WHERE ts >= '2022-09-01' AND ts < '2022-09-02' GROUP BY from_account HAVING COUNT(DISTINCT to_account) >= 20`
  - gold SQL: `SELECT COUNT(*) FROM (SELECT from_bank, from_account FROM (SELECT DISTINCT from_bank, from_account, to_bank, to_account FROM bank.transactions WHERE is_self_transfer = 0 AND ts >= '2022-09-01' AND ts < '2022-09-02') AS p GROUP BY from_bank, from_account HAVING COUNT(*) >= 20) AS f`
