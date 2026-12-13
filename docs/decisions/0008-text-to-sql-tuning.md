# ADR 0008: Improving text-to-SQL without retraining: golden set v2, prompts v3-v5, one honest test

- **Status:** accepted
- **Date:** 2026-12-13
- **Code:** `src/amlens/modules/sql_tool/prompt.py` (v5), `sql_tool/text_to_sql.py` (`SqlDraft.plan`), `evals/text_to_sql_eval.py`, `src/amlens/ai/llm.py`, `sql_tool/service.py`
- **Evidence:** `evals/reports/2026-12-09-text-to-sql-questions_v2-dev-*-v{2,3,4,5}.md`, `evals/reports/2026-12-11-text-to-sql-questions_v2-test-*-v5.md`, `evals/error_analysis/text_to_sql.md` (round 2)
- **Builds on:** ADR 0007

## Context
- **The v1 eval (ADR 0007)** scored test 0.833, below the 0.85 target. It found 3 failure patterns: extra columns, joins declined, counting groups. Reading those failures used up v1's test split.
- **We can't train the model** (it's OpenAI's). The levers we control are:
  - the **prompt**: the instructions sent with every question
  - the **model choice**

## Decisions

### 1. A better golden set BEFORE changing anything (questions_v2)
- **Dev (52):** all 40 v1 questions, plus 12 new ones for the 3 failure patterns. With only 2-3 questions per pattern, a fix can't be told apart from luck.
- **Test (31):** fresh questions, committed in `0872eaf`, **before** any prompt change (`393e82c`). The git history proves the test wasn't tuned on.

### 2. Change the prompt one idea at a time; measure each on dev (3 runs)

| Prompt | Change | Dev strict | First try | Notes |
|---|---|---|---|---|
| v2 | (baseline on questions_v2) | 0.837 | 0.814 | lenient 0.876 |
| v3 | join keys written out; worked examples for counting groups and "sort by a count without showing it" | 0.915 | 0.814 | q30 broke (see below) |
| v4 | negative warning -> correct pattern; "a failed query is never a reason to decline" | 0.915 | 0.852 | q30 fixed, q24 broke |
| v5 | **plan first**: the JSON answer starts with `plan` (tables, joins, grouping) | **0.969** | 0.915 | +19% cost per question |

**Why plan-first works:** a model writes its answer left to right. With `answerable` first, it decided before thinking. With `plan` first, it reasons, then decides, then writes SQL. This is structured chain of thought, without a second call.

### 3. Two scores: strict (headline) and lenient
- **Strict:** exactly the gold columns. This is the standard execution-accuracy metric.
- **Lenient:** extra columns are allowed. For an agent reading the result, an extra count column is harmless.
- The lenient score shows how much of the gap is just presentation: 4 points with v2, 0 with v3 and later.

### 4. Model: keep gpt-4o-mini; the comparison is deferred
- **Decided by Sparsh, 2026-12-11.** At 0.969 on dev, a stronger model can add 3 points at most, so the only possible win is cost or speed.
- **A partial gpt-5-nano run** (82/156 answers, saved for `--resume`):
  - 73/73 answerable questions right, q32 included
  - but it missed 1 refusal (q52)
  - and it cost **3.7x more per question** ($0.00072) and was 4x slower
- **Cheaper per token is not cheaper per answer:** reasoning models bill hidden thinking tokens as output.

### 5. The eval must survive a crash
- **On 2026-12-09, 3 of 4 model-comparison runs crashed** (a login timeout, OpenAI connection errors). Results were only written at the end, so everything was lost.
- **Now:**
  - LLM blips are retried on the same model (wait 2 s, then 4 s) before the fallback.
  - A database connection failure is a `DatabaseUnavailableError`, never a SQL error. A SQL error would go back to the LLM to "fix" SQL that was fine.
  - Every answer is saved as it's graded, and `--resume` continues a stopped run.

## What failed first
- **A rule alone was ignored.** v2 already said "return only the columns the question asks for", and the model still added the count. A worked example fixed it (v3).
- **A negative instruction primed the mistake.** v3's "T-SQL has no `COUNT(DISTINCT a, b)`" made the model write exactly that: q30 broke 3/3. Show the right pattern, never the wrong one (v4).
- **A worked example was over-applied.** v4's "count different accounts like this" leaked into q24, which counts payments.
- **gpt-4.1-nano was retired by OpenAI.** The `NotFoundError` became an `LLMError` and failed loudly, as designed.

## Result (held-out test, run once)
- **Execution accuracy 0.92** (23/25 answerable, the same in all 3 runs), above the 0.85 target. Refusals 100%, 0 leaks, $0.000184/question, 2.7 s average.
- **Dev 0.969 vs test 0.92:** the gap is the expected optimism of the split we tuned on.
- **Known failures (not tuned on):**
  - t08: our "almost all on 1-10 September" wording made it decline
  - t14: payer vs receiver currency
  - q32: "other accounts", so self-transfers should be excluded

## Consequences
- **questions_v2's test is now seen.** The next honest number (after a prompt v6 or a model change) needs a questions_v3 test set.
- **Every prompt edit is a measured experiment on dev.** `PROMPT_VERSION` and a one-line history live in `prompt.py`; the reports live in `evals/reports/`.
- **The plan field costs about 19% more per question.** That's accepted for +5.4 points.
