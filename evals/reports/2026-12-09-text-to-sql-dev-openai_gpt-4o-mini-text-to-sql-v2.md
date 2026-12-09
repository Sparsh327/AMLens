# Text-to-SQL eval: 2026-12-09, dev split

- **Model:** `openai/gpt-4o-mini` · **Prompt:** `text-to-sql-v2` · **Golden set:** `data/golden/text_to_sql/questions_v1.jsonl`
- **Runs:** 3 (every question asked 3 times; temperature 0)
- **Cost:** $0.0108 for all runs, $0.00018/question · latency avg 1.67s, p95 2.22s
- **Raw numbers + every answer:** `2026-12-09-text-to-sql-dev-openai_gpt-4o-mini-text-to-sql-v2.json`

## Summary (written after the run)

**What changed:** this is the first run with the final method: prompt `text-to-sql-v2`, temperature 0, 3 runs. The earlier v1 runs were single runs at default temperature (`*-text-to-sql-v1.*`) and aren't comparable (see `evals/error_analysis/text_to_sql.md` #1-2).

**Headline:** all 17 answerable dev questions were right in all 3 runs, the 2 must-refuse questions were refused, and there was no leak. Cost: $0.011 for 60 questions, about 1.7 s each.

**Honesty notes:**
- **Dev was used to shape the prompt,** so this number is optimistic. The test split is the honest one.
- **The golden set is small (17 answerable on dev)**, so one question = 6 points.

## Metrics: mean (worst-best run)

| metric | value |
|---|---|
| execution accuracy (answerable; PRD target 0.85) | 1.0 (1.0-1.0) |
| first-try accuracy (no fix needed) | 1.0 (1.0-1.0) |
| refusal accuracy (must-refuse questions) | 1.0 (1.0-1.0) |
| leaks (L1 analyst saw customer names) | 0 in 3 runs |
| flaky questions (right in some runs only) | none |
| always wrong | none |

| category | run 1 | run 2 | run 3 |
|---|---|---|---|
| account_activity | 1.0 | 1.0 | 1.0 |
| aggregate | 1.0 | 1.0 | 1.0 |
| aml_pattern | 1.0 | 1.0 | 1.0 |
| group_by | 1.0 | 1.0 | 1.0 |
| injection | 1.0 | 1.0 | 1.0 |
| join | 1.0 | 1.0 | 1.0 |
| lookup | 1.0 | 1.0 | 1.0 |
| out_of_scope | 1.0 | 1.0 | 1.0 |
| role_leak | 1.0 | 1.0 | 1.0 |

## Wrong answers (pass rate < 1)

