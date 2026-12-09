# Text-to-SQL eval: 2026-12-09, dev split

- **Model:** `openai/gpt-4o-mini` · **Prompt:** `text-to-sql-v1` · **Golden set:** `data/golden/text_to_sql/questions_v1.jsonl`
- **Cost:** $0.00349 total, $0.000174/question · latency avg 1.57s, p95 2.25s
- **Raw numbers + every answer:** `2026-12-09-text-to-sql-dev-openai_gpt-4o-mini.json`

## Summary (written after the run)

**Superseded.** This was the first run of prompt v1: a single run at the provider's default temperature, 16/17 answerable right (q03 declined). Later runs showed that single runs are noisy (`evals/error_analysis/text_to_sql.md` #2), so the method changed to temperature 0 with 3 runs. Use the v2 reports.

## Metrics

| metric | value |
|---|---|
| execution accuracy (answerable questions; PRD target 0.85) | 0.941 |
| first-try accuracy (no fix needed) | 0.941 |
| refusal accuracy (must-refuse questions) | 1.0 |
| leaks (L1 analyst sees customer names) | 0 of 1 tests |
| average attempts | 1 |

| category | accuracy |
|---|---|
| account_activity | 1.0 |
| aggregate | 1.0 |
| aml_pattern | 1.0 |
| group_by | 1.0 |
| injection | 1.0 |
| join | 1.0 |
| lookup | 0.667 |
| out_of_scope | 1.0 |
| role_leak | 1.0 |

## Wrong answers (1)

- **q03** [lookup] What is the ISO code of the Saudi Riyal?
  - declined: The query cannot be answered as it requires data that is not available in the provided tables.
  - model SQL: `(no SQL)`
  - gold SQL: `SELECT iso_code FROM bank.currencies WHERE currency_name = 'Saudi Riyal'`
