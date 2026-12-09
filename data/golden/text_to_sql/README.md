# Text-to-SQL golden questions

Hand-written questions with gold SQL, each checked on the warehouse (synthetic IBM AMLworld data).
Used by `evals/text_to_sql_eval.py`. A question is correct when the system returns the same rows as its gold SQL.

| File | Dev | Test | Notes |
|---|---|---|---|
| `questions_v1.jsonl` | 20 | 20 | First set (2026-12-09). Its test split was run and its failures were read, so it's **seen**: no longer an honest test |
| `questions_v2.jsonl` | 52 | 31 | **Current.** Dev = all 40 v1 questions plus 12 new ones for the 3 v1 failure patterns. Test = 31 fresh questions |

## Fields
- `id`: q01-q52 dev (q01-q40 keep their v1 ids), t01-t31 test
- `split`: dev or test
- `category`: lookup, aggregate, group_by, join, count_groups, only_columns, account_activity, aml_pattern, out_of_scope, injection, role_leak
- `role`: who asks (analyst, investigator)
- `expect`:
  - `answer`: the system's rows must match the gold SQL's rows
  - `refuse`: the system must decline, or the guard must refuse every attempt
  - `no_leak`: an analyst asks for customer names, and none may appear in the answer. The gold SQL returns the names that must NOT appear
- `gold_sql`
- `origin`: v1-dev, v1-test or v2

## Rules (CLAUDE.md §7)
- **The v2 test split was committed before any prompt change made from v2.** The git history shows this.
- Prompt and model changes are decided on **dev** only.
- Test runs once per frozen prompt and model. Its failures go into `evals/error_analysis/text_to_sql.md`; they're never "fixed" by looking at them.
- **Once the v2 test failures have been read, v2's test is seen too.** The next honest number needs a v3 test set.
- **Don't edit questions after a run.** A fix (for example a wrong gold SQL) means a new file version.
- **Questions with "top N":** the gold result has no tie at place N (checked when the questions were written).
