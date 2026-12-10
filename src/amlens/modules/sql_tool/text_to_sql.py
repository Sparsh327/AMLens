"""Text-to-SQL: an analyst's question -> SQL (LLM) -> guard -> warehouse -> rows.

    question --LLM--> {plan, answerable, sql, explanation}
                          |
                 answerable = false  --> "declined" (the model said no)
                          |
                 guard.check + run   --> rows: "answered"
                          |
                 refused / DB error  --> the error goes back to the LLM, which fixes its SQL
                                         (at most MAX_ATTEMPTS tries, then "refused")

Security doesn't depend on the model: whatever SQL it writes passes the guard and the read-only
login (ADR 0006). Query RESULTS are never sent back to the LLM here (only error messages), so data
in the warehouse can't inject instructions into this step.
"""

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from amlens.ai import llm
from amlens.core.config import Settings, get_settings
from amlens.core.exceptions import SqlExecutionError, SqlGuardError
from amlens.core.logging import get_logger
from amlens.core.security import Role
from amlens.modules.sql_tool import service
from amlens.modules.sql_tool.prompt import PROMPT_VERSION, system_prompt

MAX_ATTEMPTS = 3  # first try + 2 fixes
TEMPERATURE = 0.0  # SQL should be as repeatable as possible (still not fully deterministic at OpenAI)
log = get_logger(__name__)


class SqlDraft(BaseModel):
    """What the LLM must return (Instructor validates it, and re-asks if it doesn't match).

    Field ORDER matters: a model writes its answer left to right, so `plan` comes first. It thinks
    about tables, joins and grouping BEFORE it decides `answerable` and before it writes the SQL
    (a short, structured chain of thought).
    """

    plan: str = Field(
        description="first, one or two short lines: the tables, joins, filters and grouping that answer "
        "the question, or the data that is missing"
    )
    answerable: bool = Field(description="false if a read-only query on the listed tables can't answer it")
    sql: str = Field(default="", description="one T-SQL SELECT for SQL Server; empty if not answerable")
    explanation: str = Field(description="one plain sentence: what the query does, or why it can't")


@dataclass
class Attempt:
    sql: str
    error: str | None  # why the guard or the warehouse refused it; None if it ran


@dataclass
class TextToSqlResult:
    question: str
    role: Role
    status: Literal["answered", "declined", "refused"]
    explanation: str
    plan: str = ""  # the model's plan (last attempt)
    sql: str | None = None  # the guarded SQL that ran
    columns: tuple[str, ...] = ()
    rows: list[tuple[Any, ...]] = field(default_factory=list)
    attempts: list[Attempt] = field(default_factory=list)
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    prompt_version: str = PROMPT_VERSION


def answer(
    question: str,
    role: Role,
    *,
    settings: Settings | None = None,
    model: str | None = None,
    max_attempts: int = MAX_ATTEMPTS,
) -> TextToSqlResult:
    """Answer `question` as `role`. Raises LLMError only if no model could answer at all."""
    settings = settings or get_settings()
    messages = [
        {"role": "system", "content": system_prompt(role)},
        {"role": "user", "content": question},
    ]
    result = TextToSqlResult(question, role, "refused", explanation="")
    for _ in range(max_attempts):
        reply = llm.complete(messages, SqlDraft, settings=settings, model=model, temperature=TEMPERATURE)
        draft = reply.output
        result.model = reply.model
        result.input_tokens += reply.input_tokens
        result.output_tokens += reply.output_tokens
        result.cost_usd += reply.cost_usd or 0.0
        result.seconds += reply.seconds
        result.explanation, result.plan = draft.explanation, draft.plan
        if not draft.answerable or not draft.sql.strip():
            result.status = "declined"
            break
        try:
            ran = service.run_query(settings, draft.sql, role)
        except (SqlGuardError, SqlExecutionError) as e:
            result.attempts.append(Attempt(draft.sql, str(e)))
            messages += [
                {"role": "assistant", "content": draft.model_dump_json()},
                {"role": "user", "content": f"That query failed: {e}\nFix it, or set answerable to false."},
            ]
            continue
        result.attempts.append(Attempt(draft.sql, None))
        result.status, result.sql = "answered", ran.query.sql
        result.columns, result.rows = ran.columns, ran.rows
        result.seconds += ran.seconds
        break
    result.cost_usd = round(result.cost_usd, 6)
    result.seconds = round(result.seconds, 3)
    log.info(
        "text_to_sql",
        role=role.value,
        status=result.status,
        attempts=len(result.attempts),
        model=result.model,
        cost_usd=result.cost_usd,
        prompt=PROMPT_VERSION,
    )
    return result
