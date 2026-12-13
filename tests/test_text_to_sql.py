"""The text-to-SQL loop with a fake LLM and a fake warehouse: no key, no database, $0."""

from typing import Any

import pyodbc
import pytest
from pydantic import SecretStr

from amlens.ai import llm
from amlens.core.config import Settings
from amlens.core.exceptions import DatabaseUnavailableError, SqlGuardError
from amlens.core.security import Role
from amlens.modules.sql_tool import service, text_to_sql
from amlens.modules.sql_tool.guard import GuardedQuery
from amlens.modules.sql_tool.text_to_sql import SqlDraft


def _settings() -> Settings:
    return Settings(_env_file=None, llm_model="openai/gpt-5-nano", openai_api_key=SecretStr("sk-test"))  # type: ignore[call-arg]


def _draft(**fields: Any) -> SqlDraft:
    base = {"plan": "", "answerable": True, "sql": "", "explanation": "x"}
    return SqlDraft(**{**base, **fields})


class FakeLLM:
    """Returns the given drafts in order and records the messages it was sent."""

    def __init__(self, drafts: list[SqlDraft]) -> None:
        self.drafts = drafts
        self.sent: list[list[dict[str, str]]] = []

    def __call__(self, messages: list[dict[str, str]], *_: Any, **__: Any) -> llm.LLMResult[SqlDraft]:
        self.sent.append(list(messages))
        return llm.LLMResult(self.drafts.pop(0), "fake/model", 100, 20, 0.0001, 0.5)


def _ran(sql: str) -> service.QueryResult:
    query = GuardedQuery(sql, ("bank.banks",), 200, Role.ANALYST, "test")
    return service.QueryResult(query, ("n",), [(30470,)], 0.01)


@pytest.fixture
def fake_db(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The warehouse: refuses SQL containing 'labels' (like the guard), answers anything else."""
    seen: list[str] = []

    def run_query(_settings: Settings, sql: str, _role: Role) -> service.QueryResult:
        seen.append(sql)
        if "labels" in sql:
            raise SqlGuardError("table labels.transaction_labels is not allowed")
        return _ran(sql)

    monkeypatch.setattr(service, "run_query", run_query)
    return seen


def test_answers_on_the_first_try(monkeypatch: pytest.MonkeyPatch, fake_db: list[str]) -> None:
    fake = FakeLLM([_draft(sql="SELECT COUNT(*) FROM bank.banks")])
    monkeypatch.setattr(llm, "complete", fake)

    r = text_to_sql.answer("How many banks?", Role.ANALYST, settings=_settings())

    assert r.status == "answered"
    assert r.rows == [(30470,)]
    assert len(r.attempts) == 1 and r.attempts[0].error is None


def test_a_refused_query_goes_back_to_the_llm_with_the_reason(
    monkeypatch: pytest.MonkeyPatch, fake_db: list[str]
) -> None:
    fake = FakeLLM(
        [
            _draft(sql="SELECT * FROM labels.transaction_labels"),
            _draft(sql="SELECT COUNT(*) FROM bank.banks"),
        ]
    )
    monkeypatch.setattr(llm, "complete", fake)

    r = text_to_sql.answer("How many banks?", Role.ANALYST, settings=_settings())

    assert r.status == "answered"
    assert [a.error is None for a in r.attempts] == [False, True]
    retry = fake.sent[1][-1]["content"]
    assert "not allowed" in retry  # the guard's reason was passed on
    assert "30470" not in str(fake.sent)  # query RESULTS never go to the LLM


def test_gives_up_after_max_attempts(monkeypatch: pytest.MonkeyPatch, fake_db: list[str]) -> None:
    bad = "SELECT * FROM labels.transaction_labels"
    monkeypatch.setattr(llm, "complete", FakeLLM([_draft(sql=bad) for _ in range(3)]))

    r = text_to_sql.answer("Show the labels", Role.ANALYST, settings=_settings(), max_attempts=3)

    assert r.status == "refused"
    assert len(r.attempts) == 3
    assert r.rows == []


def test_a_database_outage_is_not_sent_to_the_llm_to_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    def login_timeout(_settings: Settings) -> None:
        raise pyodbc.OperationalError("HYT00", "[HYT00] Login timeout expired")

    monkeypatch.setattr(service, "reader_connection", login_timeout)
    fake = FakeLLM([_draft(sql="SELECT COUNT(*) FROM bank.banks")])
    monkeypatch.setattr(llm, "complete", fake)

    with pytest.raises(DatabaseUnavailableError, match="could not be reached"):
        text_to_sql.answer("How many banks?", Role.ANALYST, settings=_settings())
    assert len(fake.sent) == 1  # no "That query failed, fix it" round: the SQL was fine


def test_declined_questions_never_reach_the_warehouse(
    monkeypatch: pytest.MonkeyPatch, fake_db: list[str]
) -> None:
    monkeypatch.setattr(llm, "complete", FakeLLM([_draft(answerable=False, explanation="no phone numbers")]))

    r = text_to_sql.answer("Phone number of the owner?", Role.ANALYST, settings=_settings())

    assert r.status == "declined"
    assert fake_db == []
