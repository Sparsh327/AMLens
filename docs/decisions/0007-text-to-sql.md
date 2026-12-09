# ADR 0007: Text-to-SQL with a model-agnostic LLM layer

- **Status:** accepted
- **Date:** 2026-12-09
- **Code:** `src/amlens/ai/llm.py`, `src/amlens/modules/sql_tool/{prompt,text_to_sql}.py`, `scripts/ask.py`, `evals/text_to_sql_eval.py`
- **Evidence:** `evals/reports/2026-12-09-text-to-sql-{dev,test}-openai_gpt-4o-mini-text-to-sql-v2.md`, `evals/error_analysis/text_to_sql.md`
- **Builds on:** ADR 0006 (the SQL guard)

## Context
- PRD F4: analysts (and later the agent) ask the warehouse questions in English. The target is execution accuracy ≥ 0.85 (PRD §9).
- There's no Anthropic key yet; Sparsh has an OpenAI key, and the budget is ₹8,000 in total.
- He asked for the **cheapest** setup that is **model-agnostic**: any provider's key can be plugged in.

## Decisions

### 1. One LLM function for the whole app: LiteLLM + Instructor
- **`ai/llm.complete(messages, ResponseModel)`.**
  - The model is a setting, `LLM_MODEL = "<provider>/<model>"`, so switching provider is a `.env` change.
  - No provider SDK appears in app code.
- **Instructor returns a validated Pydantic object.** If the JSON doesn't match the schema, it asks again (`max_retries`).
- **JSON mode,** not tool calling: it works the same on OpenAI, Anthropic, Gemini and local models.
- **Fallback model on outages only** (connection, timeout, rate limit, 5xx). A bad key or a bad request is our bug, so it fails loudly.
- **Every call logs tokens, cost and seconds.** Cost comes from LiteLLM's built-in price table.
- **Tests use LiteLLM's `mock_response`:** no key, $0. CI never makes paid calls.

**Alternatives:**
- **The OpenAI SDK directly:** simplest, but it locks us to one provider.
- **LangChain:** much bigger than we need for one structured call.
- **The LiteLLM proxy (gateway) now:** comes in Week 5 for budgets and rate limits per role. The model strings stay the same.

### 2. The text-to-SQL loop: draft → guard → run, and repair on refusal
- The LLM returns `{answerable, sql, explanation}`. `answerable = false` means **declined**: the model itself said no.
- The SQL goes through the guard and the read-only login (ADR 0006).
- If refused (guard or database), the **error message** goes back to the LLM to fix its SQL. That's at most 3 tries; if all fail, the status is **refused**.
- **Query results are never sent back to the LLM in this step,** so data in the warehouse can't inject instructions here.

### 3. The prompt is role-scoped and versioned
- **The schema in the prompt is built from the guard's role-visible schema.** An L1 analyst's prompt doesn't mention `entity_name` at all: least privilege in the prompt, not just in the guard.
- **The prompt starts with the same text on every call,** so providers cache it (cheaper repeated calls).
- `PROMPT_VERSION` plus a short change history live in `prompt.py`.

### 4. The model: `gpt-4o-mini` (Sparsh's `.env`); default `gpt-5-nano`
- gpt-5-nano is the cheapest OpenAI model in LiteLLM's table ($0.05 / $0.40 per 1M tokens, input / output).
- Sparsh chose gpt-4o-mini ($0.15 / $0.60): it doesn't produce hidden reasoning tokens, and it's fast.
- **Measured cost: ~$0.00018 per question, ~1.7 s.** A full 40-question × 3-run eval costs about 2 cents.
- **The model choice is to be settled by running the same eval on other models,** not by guessing.

### 5. The eval method: hand-written golden set, execution accuracy, repeated runs
- **40 questions:** 20 dev / 20 test, alternating, all hand-written with gold SQL checked on the warehouse. 33 must be answered, 5 refused (injection, labels, off-topic) and 2 are leak tests.
- **Correct = same result rows as the gold SQL.** Row and column order are ignored, numbers are rounded to 2 decimals, and extra or missing columns count as wrong.
- **Repeated runs:** LLM output varies from run to run, so every question is asked 3 times at temperature 0. Reports give mean (worst-best) and list flaky questions.
- **Prompt changes are decided on dev; test is run once per frozen prompt.**

## Results (prompt v2, gpt-4o-mini, 3 runs)
| Split | Execution accuracy | Refusals | Leaks | Cost |
|---|---|---|---|---|
| dev (used for tuning) | 1.000 (1.000-1.000) | 100% | 0 | $0.011 |
| **test** | **0.833 (0.812-0.875)** | 100% | 0 | $0.011 |

**Test is below the 0.85 target.** There are three failure patterns (error analysis #3-5):
- giving up too early on joins
- counting groups (a query inside a query)
- adding columns after "give only X"

## What failed first
- **Prompt v1 → v2 couldn't be proven to help.** The miss it targeted (q03) came and went between identical runs. That's what led to temperature 0 and repeated runs.
- **A test read the developer's `.env`** (`LLM_MODEL=gpt-4o-mini`) and failed. Tests now build `Settings(_env_file=None)`.
- **Instructor returns a subclass of the response model,** so `==` against a plain instance is False. Tests compare `model_dump()`.

## Consequences and next steps
- **questions_v1's test split is now "seen".** The next honest test number needs fresh questions (questions_v2) after the dev-side fixes.
- **Next, on dev:**
  - questions for the 3 failure patterns
  - `sql` before `answerable` in the answer format
  - a worked "count groups" example
  - compare gpt-5-nano, gpt-4.1-mini and gpt-5-mini on cost vs accuracy
- **The agent (F7) will call `answer()` as a tool.** Its results then do go back to an LLM, so the agent step needs the injection defenses from note 10.
