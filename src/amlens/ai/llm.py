"""One door for every LLM call in AMLens: any provider, a validated answer, the cost of each call.

- Model-agnostic: LiteLLM talks to every provider through one function. The model is a string
  "<provider>/<model>" (openai/gpt-5-nano, anthropic/claude-opus-5-5, ollama/qwen2.5-coder:7b).
  Changing provider = changing LLM_MODEL in .env. No code change, no provider SDK in our code.
- Structured output: Instructor turns the reply into a Pydantic object and re-asks the model
  (max_retries) if the JSON doesn't match the schema. Callers get a typed object, never raw text.
- Fallback: if the first model is down or rate-limited, the fallback model answers (PRD: cheap
  default -> strong fallback). Bad keys and bad requests are OUR bugs: they fail, never fall back.
- Cost: every call is logged with tokens, dollars (LiteLLM's price table) and seconds, so evals
  can report cost per run.

Week 5: the LiteLLM proxy (AI gateway: budgets, rate limits per role) goes in front of this.
The model strings stay the same.
"""

import time
from dataclasses import dataclass
from typing import Any, cast

import instructor
import litellm
from instructor.core.exceptions import InstructorError
from litellm import exceptions as llm_errors
from pydantic import BaseModel

from amlens.core.config import Settings, get_settings
from amlens.core.exceptions import LLMError
from amlens.core.logging import get_logger

log = get_logger(__name__)

litellm.drop_params = True  # drop settings a model doesn't support (e.g. temperature on reasoning models)
litellm.suppress_debug_info = True

# JSON mode works on every provider (OpenAI, Anthropic, Gemini, local models), unlike tool calling
_client = instructor.from_litellm(litellm.completion, mode=instructor.Mode.JSON)

# Worth trying the fallback model: the provider is down, slow or rate-limited
_FALL_BACK_ON = (
    llm_errors.APIConnectionError,
    llm_errors.Timeout,
    llm_errors.RateLimitError,
    llm_errors.ServiceUnavailableError,
    llm_errors.InternalServerError,
)
# ...but a blip (a dropped connection, one 5xx) usually passes in seconds: retry the SAME model
# first, waiting 2 s then 4 s (exponential backoff), and only then move on to the fallback model.
TRANSIENT_RETRIES = 2
BACKOFF_S = 2.0


@dataclass(frozen=True)
class LLMResult[T]:
    output: T
    model: str  # the model that answered (the fallback, if the first one failed)
    input_tokens: int
    output_tokens: int
    cost_usd: float | None  # None if LiteLLM has no price for the model (e.g. local models)
    seconds: float


def complete[M: BaseModel](
    messages: list[dict[str, str]],
    response_model: type[M],
    *,
    settings: Settings | None = None,
    model: str | None = None,
    max_retries: int = 1,
    temperature: float | None = None,
    mock_response: str | None = None,
) -> LLMResult[M]:
    """Ask the LLM and get back a validated `response_model` object.

    model: overrides settings.llm_model (and then no fallback is tried).
    max_retries: how often to re-ask when the answer doesn't match the schema.
    temperature: 0 = least random (use for SQL, extraction); None = the provider's default.
        Models that don't accept it (some reasoning models) just ignore it (litellm.drop_params).
    mock_response: TESTS ONLY. LiteLLM returns this text instead of calling the provider (no cost).
    """
    settings = settings or get_settings()
    chain = [model] if model else [settings.llm_model, settings.llm_fallback_model]
    last_error: Exception | None = None
    args = (messages, response_model, settings, max_retries, temperature, mock_response)
    for name in [m for m in chain if m]:
        for attempt in range(TRANSIENT_RETRIES + 1):
            try:
                return _call(name, *args)
            except _FALL_BACK_ON as e:
                last_error = e
                log.warning("llm_unavailable", model=name, attempt=attempt + 1, error=type(e).__name__)
                if attempt < TRANSIENT_RETRIES:
                    time.sleep(BACKOFF_S * 2**attempt)
    raise LLMError(f"no model could answer ({', '.join(m for m in chain if m)}): {last_error}")


def _call[M: BaseModel](
    model: str,
    messages: list[dict[str, str]],
    response_model: type[M],
    settings: Settings,
    max_retries: int,
    temperature: float | None,
    mock_response: str | None,
) -> LLMResult[M]:
    t0 = time.perf_counter()
    # provider settings pass straight through to LiteLLM
    passthrough: dict[str, Any] = {
        "model": model,
        "timeout": settings.llm_timeout_s,
        **_credentials(model, settings),
    }
    if temperature is not None:
        passthrough["temperature"] = temperature
    if mock_response is not None:
        passthrough["mock_response"] = mock_response
    try:
        output, raw = _client.chat.completions.create_with_completion(
            messages=cast(Any, messages),  # plain role/content dicts; Instructor types them as OpenAI's
            response_model=response_model,
            max_retries=max_retries,
            **passthrough,
        )
    except InstructorError as e:
        raise LLMError(
            f"{model} gave no valid {response_model.__name__} after {max_retries} retries: {e}"
        ) from e
    except (llm_errors.AuthenticationError, llm_errors.BadRequestError, llm_errors.NotFoundError) as e:
        raise LLMError(f"{model}: {type(e).__name__}: {e}") from e
    usage = raw.usage
    result = LLMResult(
        output=output,
        model=model,
        input_tokens=usage.prompt_tokens,
        output_tokens=usage.completion_tokens,
        cost_usd=_cost(raw),
        seconds=round(time.perf_counter() - t0, 3),
    )
    log.info(
        "llm_call",
        model=model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_usd=result.cost_usd,
        seconds=result.seconds,
    )
    return result


def _credentials(model: str, settings: Settings) -> dict[str, str]:
    """The key (or local address) for the model's provider, from settings / .env."""
    provider = model.split("/", 1)[0]
    if provider == "ollama":
        return {"api_base": settings.ollama_base_url}
    keys = {
        "openai": settings.openai_api_key,
        "anthropic": settings.anthropic_api_key,
        "gemini": settings.gemini_api_key,
    }
    if provider not in keys:
        raise LLMError(
            f"unknown provider {provider!r} in {model!r}: add its key to Settings and _credentials"
        )
    key = keys[provider]
    if key is None:
        raise LLMError(f"{model} needs {provider.upper()}_API_KEY in .env")
    return {"api_key": key.get_secret_value()}


def _cost(raw: Any) -> float | None:
    try:
        return round(float(litellm.completion_cost(completion_response=raw)), 6)
    except Exception:  # noqa: BLE001 - LiteLLM raises a plain Exception for models missing from its price table
        return None
