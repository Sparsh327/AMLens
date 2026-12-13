"""The model-agnostic LLM layer, tested with LiteLLM's mock responses: no API key, no cost."""

import pytest
from litellm import exceptions as llm_errors
from pydantic import BaseModel, SecretStr

from amlens.ai import llm
from amlens.core.config import Settings
from amlens.core.exceptions import LLMError


class Answer(BaseModel):
    sql: str
    confidence: float


def _settings(**overrides: object) -> Settings:
    """Settings WITHOUT the developer's .env, so tests don't depend on someone's local LLM_MODEL."""
    base: dict[str, object] = {"llm_model": "openai/gpt-5-nano", "openai_api_key": SecretStr("sk-test")}
    return Settings(_env_file=None, **{**base, **overrides})  # type: ignore[arg-type, call-arg]


def test_returns_a_validated_object_with_tokens_and_cost() -> None:
    result = llm.complete(
        [{"role": "user", "content": "how many banks?"}],
        Answer,
        settings=_settings(),
        mock_response='{"sql": "SELECT COUNT(*) FROM bank.banks", "confidence": 0.9}',
    )
    assert isinstance(result.output, Answer)
    assert result.output.model_dump() == {"sql": "SELECT COUNT(*) FROM bank.banks", "confidence": 0.9}
    assert result.model == "openai/gpt-5-nano"
    assert result.input_tokens > 0 and result.output_tokens > 0
    assert result.cost_usd is not None and result.cost_usd >= 0


def test_an_answer_that_does_not_match_the_schema_fails_clearly() -> None:
    with pytest.raises(LLMError, match="no valid Answer"):
        llm.complete(
            [{"role": "user", "content": "q"}],
            Answer,
            settings=_settings(),
            max_retries=0,
            mock_response='{"sql": "SELECT 1"}',  # confidence missing
        )


def test_the_model_is_just_a_setting() -> None:
    settings = _settings(llm_model="anthropic/claude-opus-5-5", anthropic_api_key=SecretStr("sk-ant-test"))
    result = llm.complete(
        [{"role": "user", "content": "q"}],
        Answer,
        settings=settings,
        mock_response='{"sql": "SELECT 1", "confidence": 1}',
    )
    assert result.model == "anthropic/claude-opus-5-5"


def test_missing_key_names_the_env_variable() -> None:
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY"):
        llm.complete(
            [{"role": "user", "content": "q"}],
            Answer,
            settings=_settings(anthropic_api_key=None),
            model="anthropic/claude-opus-5-5",
            mock_response="{}",
        )


def _blip() -> Exception:
    return llm_errors.APIConnectionError("Connection error", "openai", "openai/gpt-5-nano")


def test_a_blip_is_retried_on_the_same_model_then_the_fallback_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    waits: list[float] = []

    def call(model: str, *_: object) -> str:
        calls.append(model)
        if model == "openai/gpt-5-nano":
            raise _blip()  # the first model stays down
        return "answer"

    monkeypatch.setattr(llm, "_call", call)
    monkeypatch.setattr(llm.time, "sleep", waits.append)
    settings = _settings(llm_fallback_model="openai/gpt-4o-mini")

    assert llm.complete([{"role": "user", "content": "q"}], Answer, settings=settings) == "answer"
    assert calls == ["openai/gpt-5-nano"] * 3 + ["openai/gpt-4o-mini"]  # 1 try + 2 retries, then fallback
    assert waits == [2.0, 4.0]  # exponential backoff


def test_a_long_outage_fails_clearly(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(*_: object) -> str:
        raise _blip()

    monkeypatch.setattr(llm, "_call", down)
    monkeypatch.setattr(llm.time, "sleep", lambda _s: None)
    with pytest.raises(LLMError, match="no model could answer"):
        llm.complete([{"role": "user", "content": "q"}], Answer, settings=_settings())


def test_unknown_provider_is_refused() -> None:
    with pytest.raises(LLMError, match="unknown provider"):
        llm.complete([{"role": "user", "content": "q"}], Answer, settings=_settings(), model="acme/model-1")
