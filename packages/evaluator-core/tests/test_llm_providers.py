"""Free-tier providers: OpenAI-compatible client, provider selection, 429 handling."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from ilk_evaluator.llm import (
    BillingRequiredError,
    Budget,
    BudgetExceededError,
    CallLog,
    GeminiClient,
    LLMOutputError,
    LLMRequest,
    LLMTransportError,
    OpenAICompatibleClient,
    RateLimitedError,
    call_with_rate_limit,
    load_settings,
    make_client,
)
from ilk_evaluator.llm.ratelimit import parse_duration, retry_after_from_headers

NOW = 1_800_000_000.0  # a realistic Unix time (2027)


class Answer(BaseModel):
    word: str
    n: int


def request(user: str = "hello") -> LLMRequest:
    return LLMRequest(
        purpose="test",
        prompt_id="t.echo",
        prompt_version="1",
        system="system text",
        user=user,
        response_schema=Answer,
    )


# --- settings / provider selection --------------------------------------------------------


@pytest.mark.parametrize(
    ("provider", "base_url", "key_env", "model"),
    [
        ("groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY", "openai/gpt-oss-20b"),
        ("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "x/y:free"),
        ("ollama", "http://localhost:11434/v1", "", "llama3.2"),
    ],
)
def test_provider_selection(provider: str, base_url: str, key_env: str, model: str) -> None:
    env = {"ILK_LLM_PROVIDER": provider}
    if provider != "groq":
        env["ILK_LLM_MODEL"] = model
    s = load_settings(env)
    assert (s.provider, s.model) == (provider, model)
    cfg = s.provider_config
    assert (cfg.kind, cfg.base_url, cfg.api_key_env) == ("openai_compatible", base_url, key_env)


def test_unknown_provider_and_missing_model() -> None:
    with pytest.raises(ValueError):
        load_settings({"ILK_LLM_PROVIDER": "nope"})
    with pytest.raises(ValueError, match="ILK_LLM_MODEL"):
        load_settings({"ILK_LLM_PROVIDER": "ollama"})


def test_free_tier_is_default_and_costs_zero() -> None:
    free = load_settings({})
    assert free.tier == "free"
    assert free.cost("gemini-3.1-flash-lite", 1_000_000, 1_000_000) == 0.0
    paid = load_settings({"ILK_LLM_TIER": "paid"})
    assert paid.cost("gemini-3.1-flash-lite", 1_000_000, 1_000_000) == pytest.approx(1.75)
    with pytest.raises(ValueError):
        load_settings({"ILK_LLM_TIER": "gold"})


def test_make_client_picks_implementation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "k")
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    assert isinstance(
        make_client(load_settings({"ILK_LLM_PROVIDER": "groq"})), OpenAICompatibleClient
    )
    assert isinstance(make_client(load_settings({})), GeminiClient)


# --- OpenAI-compatible client --------------------------------------------------------------


class FakeTransport:
    def __init__(self, *responses: tuple[int, dict[str, str], Any]) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def __call__(
        self, url: str, headers: dict[str, str], body: bytes, timeout: float
    ) -> tuple[int, dict[str, str], bytes]:
        self.requests.append({"url": url, "headers": headers, "body": json.loads(body)})
        status, h, payload = self.responses[min(len(self.requests) - 1, len(self.responses) - 1)]
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return status, h, raw


def completion(
    content: str, prompt_tokens: int = 50, completion_tokens: int = 10
) -> dict[str, Any]:
    return {
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }


def groq_client(
    tmp_path: Path, transport: FakeTransport, monkeypatch: pytest.MonkeyPatch, **env: str
) -> tuple[OpenAICompatibleClient, list[float]]:
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    settings = load_settings(
        {"ILK_LLM_PROVIDER": "groq", "ILK_LLM_LOG": str(tmp_path / "calls.jsonl"), **env}
    )
    sleeps: list[float] = []
    client = OpenAICompatibleClient(
        settings=settings,
        budget=Budget(1.0, max_calls=100),
        log=CallLog(settings.log_path),
        transport=transport,
        sleep=sleeps.append,
    )
    return client, sleeps


def test_openai_compatible_request_and_response(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = FakeTransport((200, {}, completion('{"word": "ok", "n": 2}')))
    client, _ = groq_client(tmp_path, t, monkeypatch)
    resp = client.generate_structured(request("secret user text"))
    assert resp.parsed == Answer(word="ok", n=2)
    assert (resp.input_tokens, resp.output_tokens, resp.cost_usd_estimate) == (50, 10, 0.0)
    sent = t.requests[0]
    assert sent["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer test-key"
    body = sent["body"]
    assert body["model"] == "openai/gpt-oss-20b"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"]["properties"].keys() == {"word", "n"}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    log = (tmp_path / "calls.jsonl").read_text(encoding="utf-8")
    assert "secret user text" not in log and "test-key" not in log
    assert json.loads(log.splitlines()[0])["client"] == "groq"


def test_json_object_mode_and_code_fences(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = FakeTransport((200, {}, completion('```json\n{"word": "a", "n": 1}\n```')))
    client, _ = groq_client(tmp_path, t, monkeypatch)
    object.__setattr__(client.config, "json_mode", "json_object")
    assert client.generate_structured(request()).parsed == Answer(word="a", n=1)
    assert t.requests[0]["body"]["response_format"] == {"type": "json_object"}


def test_invalid_output_retried_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = FakeTransport((200, {}, completion("nope")))
    client, _ = groq_client(tmp_path, t, monkeypatch)
    with pytest.raises(LLMOutputError):
        client.generate_structured(request())
    assert len(t.requests) == 3


def test_http_error_is_transport_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = FakeTransport((400, {}, {"error": {"message": "bad request"}}))
    client, _ = groq_client(tmp_path, t, monkeypatch)
    with pytest.raises(LLMTransportError, match="HTTP 400"):
        client.generate_structured(request())


def test_missing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    with pytest.raises(LLMTransportError, match="GROQ_API_KEY"):
        OpenAICompatibleClient(settings=load_settings({"ILK_LLM_PROVIDER": "groq"}))


def test_ollama_needs_no_key(tmp_path: Path) -> None:
    t = FakeTransport((200, {}, completion('{"word": "x", "n": 3}')))
    s = load_settings({"ILK_LLM_PROVIDER": "ollama", "ILK_LLM_MODEL": "llama3.2"})
    client = OpenAICompatibleClient(
        settings=s, budget=Budget(1), log=CallLog(tmp_path / "c.jsonl"), transport=t
    )
    assert client.generate_structured(request()).parsed == Answer(word="x", n=3)
    assert "Authorization" not in t.requests[0]["headers"]
    assert t.requests[0]["url"] == "http://localhost:11434/v1/chat/completions"


# --- 429 handling --------------------------------------------------------------------------


def test_429_honours_retry_after_then_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = FakeTransport(
        (429, {"retry-after": "7"}, {"error": "rate"}),
        (429, {"Retry-After": "2.5"}, {"error": "rate"}),
        (200, {}, completion('{"word": "ok", "n": 1}')),
    )
    client, sleeps = groq_client(tmp_path, t, monkeypatch)
    assert client.generate_structured(request()).parsed == Answer(word="ok", n=1)
    assert sleeps == [7.0, 2.5]
    assert len(t.requests) == 3


def test_429_gives_up_after_three_retries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = FakeTransport((429, {"retry-after": "1"}, {"error": "rate"}))
    client, sleeps = groq_client(tmp_path, t, monkeypatch)
    with pytest.raises(RateLimitedError):
        client.generate_structured(request())
    assert len(t.requests) == 4 and sleeps == [1.0, 1.0, 1.0]


def test_429_with_huge_wait_is_not_waited_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = FakeTransport((429, {"retry-after": "3600"}, {"error": "daily quota"}))
    client, sleeps = groq_client(tmp_path, t, monkeypatch)
    with pytest.raises(RateLimitedError, match="not waiting"):
        client.generate_structured(request())
    assert sleeps == [] and len(t.requests) == 1


def test_gemini_429_uses_retry_delay(tmp_path: Path) -> None:
    calls = {"n": 0}

    class FakeApiError(Exception):
        code = 429

    def generate(**kw: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise FakeApiError("429 RESOURCE_EXHAUSTED. {'retryDelay': '12s'}")
        usage = SimpleNamespace(
            prompt_token_count=5, candidates_token_count=5, thoughts_token_count=0
        )
        return SimpleNamespace(text='{"word": "g", "n": 9}', usage_metadata=usage)

    settings = load_settings({"ILK_LLM_LOG": str(tmp_path / "c.jsonl")})
    client = GeminiClient(settings=settings, budget=Budget(1), generate=generate)
    sleeps: list[float] = []
    client.sleep = sleeps.append
    resp = client.generate_structured(request())
    assert resp.parsed == Answer(word="g", n=9) and resp.cost_usd_estimate == 0.0
    assert sleeps == [12.0]


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({"Retry-After": "30"}, 30.0),
        ({"x-ratelimit-reset-tokens": "7.66s"}, 7.66),
        ({"x-ratelimit-reset-requests": "2m59.56s", "x-ratelimit-reset-tokens": "1s"}, 179.56),
        ({"X-RateLimit-Reset": str(int((NOW + 42) * 1000))}, 42.0),  # epoch ms
        ({}, None),
    ],
)
def test_retry_after_from_headers(headers: dict[str, str], expected: float | None) -> None:
    got = retry_after_from_headers(headers, now=lambda: NOW)
    assert got == (pytest.approx(expected) if expected is not None else None)


def test_parse_duration() -> None:
    assert parse_duration("250ms") == 0.25
    assert parse_duration("1h2m3s") == 3723
    assert parse_duration("nonsense") is None


def test_rate_limit_without_hint_uses_backoff() -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    def flaky() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise RateLimitedError("429")
        return "ok"

    assert call_with_rate_limit(flaky, sleep=sleeps.append) == "ok"
    assert sleeps == [2.0, 5.0]


# --- budget on the free tier ----------------------------------------------------------------


def test_call_cap_still_guards_the_free_tier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    t = FakeTransport((200, {}, completion('{"word": "ok", "n": 1}')))
    client, _ = groq_client(tmp_path, t, monkeypatch)
    client.budget = Budget(1.0, max_calls=2)
    client.generate_structured(request())
    client.generate_structured(request())
    with pytest.raises(BudgetExceededError, match="call cap"):
        client.generate_structured(request())
    assert len(t.requests) == 2 and client.budget.spent_usd == 0.0


# --- live -----------------------------------------------------------------------------------


@pytest.mark.live
def test_live_groq_structured_smoke() -> None:
    if not os.environ.get("GROQ_API_KEY"):
        pytest.skip("GROQ_API_KEY not set")
    client = OpenAICompatibleClient(settings=load_settings({"ILK_LLM_PROVIDER": "groq"}))
    resp = client.generate_structured(request("Return the word 'merhaba' and the number 7."))
    assert isinstance(resp.parsed, Answer) and resp.cost_usd_estimate == 0.0


def test_gemini_402_billing_error_stops_with_billing_required(tmp_path: Path) -> None:
    """A billing error (402 / depleted prepay credits) must stop immediately with
    BillingRequiredError, never be retried (found in the live smoke run)."""
    calls = {"n": 0}

    class FakeApiError(Exception):
        code = 402

    def generate(**kw: Any) -> Any:
        calls["n"] += 1
        raise FakeApiError(
            "402 RESOURCE_EXHAUSTED. {'message': 'Your prepayment credits are depleted.'}"
        )

    settings = load_settings({"ILK_LLM_LOG": str(tmp_path / "c.jsonl")})
    client = GeminiClient(settings=settings, budget=Budget(1), generate=generate)
    sleeps: list[float] = []
    client.sleep = sleeps.append
    with pytest.raises(BillingRequiredError, match="ücretsiz katmanda değil"):
        client.generate_structured(request())
    assert calls["n"] == 1 and sleeps == []


@pytest.mark.parametrize(
    ("status", "payload"),
    [
        (402, {"error": {"message": "Payment required"}}),
        (400, {"error": {"message": "Billing is not enabled for this project", "code": "billing"}}),
        (403, {"error": {"message": "Insufficient credits; please add a prepayment"}}),
    ],
)
def test_openai_compatible_billing_errors_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int, payload: dict[str, Any]
) -> None:
    t = FakeTransport((status, {}, payload))
    client, sleeps = groq_client(tmp_path, t, monkeypatch)
    with pytest.raises(BillingRequiredError, match="free tier"):
        client.generate_structured(request())
    assert len(t.requests) == 1 and sleeps == []


def test_billing_error_is_not_a_swallowable_llm_error() -> None:
    # Callers that fall back on LLMError (e.g. story generation) must not hide it.
    from ilk_evaluator.llm import LLMError

    assert not issubclass(BillingRequiredError, LLMError)


def test_groq_json_validate_failed_is_invalid_output_not_transport_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Groq answers 400 json_validate_failed when generation did not match the schema
    (e.g. reasoning used up the token budget); that is invalid output, re-requested."""
    failed = {
        "error": {
            "message": "Failed to validate JSON.",
            "type": "invalid_request_error",
            "code": "json_validate_failed",
            "failed_generation": "",
        }
    }
    t = FakeTransport((400, {}, failed), (200, {}, completion('{"word": "ok", "n": 4}')))
    client, _ = groq_client(tmp_path, t, monkeypatch)
    assert client.generate_structured(request()).parsed == Answer(word="ok", n=4)
    assert len(t.requests) == 2
    t2 = FakeTransport((400, {}, failed))
    client2, _ = groq_client(tmp_path, t2, monkeypatch)
    with pytest.raises(LLMOutputError):
        client2.generate_structured(request())
    assert len(t2.requests) == 3


def test_reasoning_effort_only_for_gpt_oss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    t = FakeTransport((200, {}, completion('{"word": "ok", "n": 1}')))
    client, _ = groq_client(tmp_path, t, monkeypatch)
    client.generate_structured(request())
    assert t.requests[0]["body"]["reasoning_effort"] == "low"
    t2 = FakeTransport((200, {}, completion('{"word": "ok", "n": 1}')))
    client2, _ = groq_client(tmp_path, t2, monkeypatch, ILK_LLM_MODEL="llama-3.3-70b-versatile")
    client2.generate_structured(request())
    assert "reasoning_effort" not in t2.requests[0]["body"]


def test_groq_429_mentioning_billing_page_is_a_rate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Groq's TPM 429 links to its billing page; it is still a rate limit (found live)."""
    body = {
        "error": {
            "message": "Rate limit reached for model on tokens per minute (TPM): Limit 8000. "
            "Please try again in 8.39s. Need more tokens? Upgrade to Dev Tier today at "
            "https://console.groq.com/settings/billing",
            "type": "tokens",
            "code": "rate_limit_exceeded",
        }
    }
    t = FakeTransport(
        (429, {"retry-after": "9"}, body), (200, {}, completion('{"word": "ok", "n": 1}'))
    )
    client, sleeps = groq_client(tmp_path, t, monkeypatch)
    assert client.generate_structured(request()).parsed == Answer(word="ok", n=1)
    assert sleeps == [9.0]


def test_openai_insufficient_quota_429_is_billing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {"error": {"message": "You exceeded your current quota", "code": "insufficient_quota"}}
    t = FakeTransport((429, {}, body))
    client, sleeps = groq_client(tmp_path, t, monkeypatch)
    with pytest.raises(BillingRequiredError):
        client.generate_structured(request())
    assert sleeps == []
