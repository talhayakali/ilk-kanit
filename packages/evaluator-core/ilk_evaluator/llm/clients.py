"""LLM clients: Gemini and OpenAI-compatible (real), Fake (tests), RecordReplay (fixtures)."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from ilk_evaluator.llm.accounting import Budget, CallLog, CallRecord
from ilk_evaluator.llm.config import LLMSettings, ProviderConfig, load_settings
from ilk_evaluator.llm.ratelimit import (
    RateLimitedError,
    call_with_rate_limit,
    retry_after_from_headers,
)
from ilk_evaluator.llm.types import (
    BillingRequiredError,
    BudgetExceededError,
    LLMClient,
    LLMOutputError,
    LLMRequest,
    LLMResponse,
    LLMTransportError,
    ReplayMissError,
)

API_KEY_ENV = "GEMINI_API_KEY"
MAX_INVALID_OUTPUT_RETRIES = 2

_BILLING_MARKERS = (
    "billing",
    "prepayment",
    "prepay",
    "credits are depleted",
    "insufficient credits",
    "insufficient_quota",
    "payment required",
)


def is_billing_error(status: int | None, text: str) -> bool:
    """402; a 429 only for OpenAI-style ``insufficient_quota`` (other 429s are rate limits,
    even when the message links to a billing page); any other 4xx whose message is about
    billing or prepaid credits."""
    lowered = text.lower()
    if status == 402:
        return True
    if status == 429:
        return "insufficient_quota" in lowered
    return (
        status is not None and 400 <= status < 500 and any(m in lowered for m in _BILLING_MARKERS)
    )


_default_budget: Budget | None = None
_default_budget_lock = threading.Lock()


def process_budget(settings: LLMSettings | None = None) -> Budget:
    """The process-wide budget (``ILK_LLM_BUDGET_USD``, default from defaults.toml)."""
    global _default_budget
    with _default_budget_lock:
        if _default_budget is None:
            s = settings or load_settings()
            _default_budget = Budget(s.budget_usd, max_calls=s.max_calls)
        return _default_budget


def _check_output_cap(req: LLMRequest, settings: LLMSettings) -> None:
    if req.max_output_tokens > settings.max_output_tokens:
        raise BudgetExceededError(
            f"max_output_tokens {req.max_output_tokens} exceeds the per-call cap "
            f"{settings.max_output_tokens}"
        )


# --- Gemini -----------------------------------------------------------------------------

GenerateFn = Callable[..., Any]


class GeminiClient:
    """Gemini with JSON-schema structured output, re-validated with pydantic.

    Invalid output is re-requested at most twice, then ``LLMOutputError``. (This is
    unrelated to ADR 0009, which forbids retries of requests to candidates' servers.)
    The API key is read only from ``GEMINI_API_KEY``.
    """

    def __init__(
        self,
        *,
        settings: LLMSettings | None = None,
        budget: Budget | None = None,
        log: CallLog | None = None,
        generate: GenerateFn | None = None,
    ) -> None:
        self.settings = settings or load_settings()
        self.model = self.settings.model
        self.budget = budget or process_budget(self.settings)
        self.log = log or CallLog(self.settings.log_path)
        self.sleep: Callable[[float], None] = time.sleep
        if generate is None:
            key_env = self.settings.providers["gemini"].api_key_env or API_KEY_ENV
            key = os.environ.get(key_env)
            if not key:
                raise LLMTransportError(f"{key_env} is not set")
            from google import genai

            # Keep the SDK client alive: it closes its HTTP session when collected.
            self._sdk_client: Any = genai.Client(api_key=key)
            generate = self._sdk_client.models.generate_content
        self._generate = generate

    def generate_structured(self, req: LLMRequest) -> LLMResponse:
        from google.genai import types

        _check_output_cap(req, self.settings)
        config = types.GenerateContentConfig(
            system_instruction=req.system,
            temperature=req.temperature,
            max_output_tokens=req.max_output_tokens,
            response_mime_type="application/json",
            response_json_schema=req.response_schema.model_json_schema(),
        )
        last_error = "no attempt made"

        def call() -> Any:
            try:
                return self._generate(model=self.model, contents=req.user, config=config)
            except Exception as exc:  # SDK/network errors
                code = getattr(exc, "code", None)
                if is_billing_error(code if isinstance(code, int) else None, str(exc)):
                    raise BillingRequiredError("gemini", str(exc)) from exc
                if code == 429:
                    raise RateLimitedError("gemini: 429", _gemini_retry_delay(exc)) from exc
                raise LLMTransportError(f"{type(exc).__name__}: {exc}") from exc

        for attempt in range(1, MAX_INVALID_OUTPUT_RETRIES + 2):
            self.budget.check()
            t0 = time.perf_counter()
            result = call_with_rate_limit(call, sleep=self.sleep)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            usage = getattr(result, "usage_metadata", None)
            input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
            output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0) + int(
                getattr(usage, "thoughts_token_count", 0) or 0
            )
            cost = self.settings.cost(self.model, input_tokens, output_tokens)
            self.budget.charge(cost)
            raw = getattr(result, "text", None) or ""
            parsed: BaseModel | None = None
            try:
                parsed = req.response_schema.model_validate_json(raw)
            except ValidationError as exc:
                last_error = f"{exc.error_count()} validation error(s)"
            self.log.write(
                CallRecord.for_request(
                    req,
                    model=self.model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    cost_usd_estimate=round(cost, 8),
                    attempt=attempt,
                    ok=parsed is not None,
                    client="gemini",
                )
            )
            if parsed is not None:
                return LLMResponse(
                    parsed=parsed,
                    raw_text=raw,
                    model=self.model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    cost_usd_estimate=cost,
                )
        raise LLMOutputError(f"{req.prompt_id}: output never matched the schema ({last_error})")


_GEMINI_DELAY_RE = re.compile(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s")


def _gemini_retry_delay(exc: BaseException) -> float | None:
    m = _GEMINI_DELAY_RE.search(str(exc))
    return float(m.group(1)) if m else None


# --- OpenAI-compatible (Groq, OpenRouter, Ollama, ...) -----------------------------------

HttpResponse = tuple[int, dict[str, str], bytes]
Transport = Callable[[str, dict[str, str], bytes, float], HttpResponse]
HTTP_TIMEOUT = 120.0
_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)


def urllib_transport(
    url: str, headers: dict[str, str], body: bytes, timeout: float
) -> HttpResponse:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 (fixed https/localhost base URLs)
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers.items()), err.read()


class _InvalidGeneration(Exception):
    """The provider rejected its own output as not matching the schema."""


def _strip_fences(text: str) -> str:
    m = _FENCE_RE.match(text)
    return m.group(1) if m else text


class OpenAICompatibleClient:
    """Any OpenAI-compatible chat-completions API (Groq, OpenRouter, Ollama).

    Asks for JSON (``json_schema`` or ``json_object`` response format, per provider) and
    always re-validates with pydantic; invalid output is re-requested at most twice.
    429 responses are retried at most 3 times, honouring ``Retry-After``.
    """

    def __init__(
        self,
        *,
        settings: LLMSettings | None = None,
        provider: str | None = None,
        budget: Budget | None = None,
        log: CallLog | None = None,
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings or load_settings()
        name = provider or self.settings.provider
        self.config: ProviderConfig = self.settings.providers[name]
        if self.config.kind != "openai_compatible":
            raise ValueError(f"provider {name!r} is not OpenAI-compatible")
        self.model = self.settings.model if name == self.settings.provider else self.config.model
        if not self.model:
            raise ValueError(f"provider {name!r} needs a model (ILK_LLM_MODEL)")
        self.budget = budget or process_budget(self.settings)
        self.log = log or CallLog(self.settings.log_path)
        self.transport = transport or urllib_transport
        self.sleep = sleep
        self._key: str | None = None
        if self.config.api_key_env:
            self._key = os.environ.get(self.config.api_key_env)
            if not self._key:
                raise LLMTransportError(f"{self.config.api_key_env} is not set")

    def _body(self, req: LLMRequest) -> dict[str, Any]:
        schema = req.response_schema.model_json_schema()
        system = (
            f"{req.system}\n\nReply with a single JSON object only, matching this JSON "
            f"Schema:\n{json.dumps(schema, ensure_ascii=False)}"
        )
        if self.config.json_mode == "json_schema":
            response_format: dict[str, Any] = {
                "type": "json_schema",
                "json_schema": {
                    "name": req.response_schema.__name__,
                    "schema": schema,
                    "strict": False,
                },
            }
        else:
            response_format = {"type": "json_object"}
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": req.user},
            ],
            "temperature": req.temperature,
            "max_tokens": req.max_output_tokens,
            "response_format": response_format,
        }
        if self.config.reasoning_effort and "gpt-oss" in self.model:
            # Reasoning models spend output tokens on thinking; keep it short so the
            # JSON answer fits in max_tokens.
            body["reasoning_effort"] = self.config.reasoning_effort
        return body

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Content-Type": "application/json", "User-Agent": "ilk-evaluator/0.1"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            status, resp_headers, payload = self.transport(url, headers, data, HTTP_TIMEOUT)
        except OSError as exc:
            raise LLMTransportError(f"{self.config.name}: {type(exc).__name__}: {exc}") from exc
        text = payload[:2000].decode("utf-8", "replace")
        if is_billing_error(status, text):
            raise BillingRequiredError(self.config.name, f"HTTP {status}: {text}")
        if status == 429:
            raise RateLimitedError(
                f"{self.config.name}: 429", retry_after_from_headers(resp_headers)
            )
        if status == 400 and b"json_validate_failed" in payload:
            raise _InvalidGeneration("provider: output did not match the schema")
        if status >= 400:
            raise LLMTransportError(
                f"{self.config.name}: HTTP {status}: {payload[:300].decode('utf-8', 'replace')}"
            )
        try:
            parsed: dict[str, Any] = json.loads(payload)
        except ValueError as exc:
            raise LLMTransportError(f"{self.config.name}: response is not JSON") from exc
        return parsed

    def generate_structured(self, req: LLMRequest) -> LLMResponse:
        _check_output_cap(req, self.settings)
        body = self._body(req)
        last_error = "no attempt made"
        for attempt in range(1, MAX_INVALID_OUTPUT_RETRIES + 2):
            self.budget.check()
            t0 = time.perf_counter()
            try:
                data = call_with_rate_limit(lambda: self._post(body), sleep=self.sleep)
            except _InvalidGeneration as exc:
                data = {"choices": [{"message": {"content": ""}}], "usage": {}}
                last_error = str(exc)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            usage = data.get("usage") or {}
            input_tokens = int(usage.get("prompt_tokens") or 0)
            output_tokens = int(usage.get("completion_tokens") or 0)
            cost = self.settings.cost(self.model, input_tokens, output_tokens)
            self.budget.charge(cost)
            try:
                raw = str(data["choices"][0]["message"]["content"] or "")
            except (KeyError, IndexError, TypeError):
                raw = ""
            parsed: BaseModel | None = None
            if raw:
                try:
                    parsed = req.response_schema.model_validate_json(_strip_fences(raw))
                except ValidationError as exc:
                    last_error = f"{exc.error_count()} validation error(s)"
            self.log.write(
                CallRecord.for_request(
                    req,
                    model=self.model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    cost_usd_estimate=round(cost, 8),
                    attempt=attempt,
                    ok=parsed is not None,
                    client=self.config.name,
                )
            )
            if parsed is not None:
                return LLMResponse(
                    parsed=parsed,
                    raw_text=raw,
                    model=self.model,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    latency_ms=latency_ms,
                    cost_usd_estimate=cost,
                )
        raise LLMOutputError(f"{req.prompt_id}: output never matched the schema ({last_error})")


def make_client(settings: LLMSettings | None = None) -> LLMClient:
    """The real client for ``ILK_LLM_PROVIDER`` / ``ILK_LLM_MODEL``."""
    s = settings or load_settings()
    if s.provider_config.kind == "gemini":
        return GeminiClient(settings=s)
    return OpenAICompatibleClient(settings=s)


# --- Fake -------------------------------------------------------------------------------

FakeAnswer = BaseModel | Mapping[str, Any] | str


class FakeLLMClient:
    """Deterministic test double keyed by ``(prompt_id, prompt_version, sha256(user))``.

    A value may be a single answer or a sequence (returned in order; the last one
    repeats). Answers are validated against the response schema like real output; a
    ``str`` is treated as raw model text. Unknown requests raise ``KeyError``.
    """

    def __init__(
        self,
        answers: Mapping[tuple[str, str, str], FakeAnswer | Sequence[FakeAnswer]] | None = None,
        *,
        default: Callable[[LLMRequest], FakeAnswer] | None = None,
    ) -> None:
        self.answers = dict(answers or {})
        self.default = default
        self.calls: list[LLMRequest] = []
        self._served: dict[tuple[str, str, str], int] = {}

    @staticmethod
    def key(req: LLMRequest) -> tuple[str, str, str]:
        return (req.prompt_id, req.prompt_version, req.user_sha256())

    def add(self, req: LLMRequest, answer: FakeAnswer | Sequence[FakeAnswer]) -> None:
        self.answers[self.key(req)] = answer

    def generate_structured(self, req: LLMRequest) -> LLMResponse:
        self.calls.append(req)
        k = self.key(req)
        if k in self.answers:
            value = self.answers[k]
            if isinstance(value, Sequence) and not isinstance(value, str | bytes):
                n = self._served.get(k, 0)
                self._served[k] = n + 1
                answer: FakeAnswer = value[min(n, len(value) - 1)]
            else:
                answer = value
        elif self.default is not None:
            answer = self.default(req)
        else:
            raise KeyError(f"FakeLLMClient: no answer for {k[0]} v{k[1]} ({k[2][:12]}…)")
        if isinstance(answer, BaseModel):
            raw = answer.model_dump_json()
        elif isinstance(answer, str):
            raw = answer
        else:
            raw = json.dumps(dict(answer), ensure_ascii=False)
        try:
            parsed = req.response_schema.model_validate_json(raw)
        except ValidationError as exc:
            raise LLMOutputError(f"fake answer does not match schema: {exc}") from exc
        return LLMResponse(
            parsed=parsed,
            raw_text=raw,
            model="fake",
            input_tokens=0,
            output_tokens=0,
            latency_ms=0,
            cost_usd_estimate=0.0,
        )


# --- Record / replay --------------------------------------------------------------------

ReplayMode = Literal["record", "replay"]
_SAFE_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]*")


class RecordReplayClient:
    """Records real responses to JSON files and replays them without network access.

    Files: ``<dir>/<prompt_id>/v<version>/<prompt_sha256[:24]>-<n>.json`` where ``n``
    counts identical requests in order (so repeated calls replay repeated answers).
    Recordings contain the raw model text, so commit them only for synthetic inputs.
    """

    def __init__(self, directory: Path, mode: ReplayMode, inner: LLMClient | None = None) -> None:
        if mode == "record" and inner is None:
            raise ValueError("record mode needs an inner client")
        self.directory = directory
        self.mode = mode
        self.inner = inner
        self._seen: dict[str, int] = {}
        self._lock = threading.Lock()

    def _path(self, req: LLMRequest) -> Path:
        if not _SAFE_ID_RE.fullmatch(req.prompt_id) or not _SAFE_ID_RE.fullmatch(
            req.prompt_version
        ):
            raise ValueError(f"unsafe prompt id/version for a file name: {req.prompt_id!r}")
        digest = req.prompt_sha256()
        with self._lock:
            n = self._seen.get(digest, 0)
            self._seen[digest] = n + 1
        return self.directory / req.prompt_id / f"v{req.prompt_version}" / f"{digest[:24]}-{n}.json"

    def generate_structured(self, req: LLMRequest) -> LLMResponse:
        path = self._path(req)
        if self.mode == "replay":
            if not path.is_file():
                raise ReplayMissError(f"no recording at {path}")
            data = json.loads(path.read_text(encoding="utf-8"))
            parsed = req.response_schema.model_validate_json(data["raw_text"])
            return LLMResponse(
                parsed=parsed,
                raw_text=data["raw_text"],
                model=data["model"],
                input_tokens=data["input_tokens"],
                output_tokens=data["output_tokens"],
                latency_ms=0,
                cost_usd_estimate=0.0,
            )
        assert self.inner is not None  # noqa: S101 (checked in __init__)
        resp = self.inner.generate_structured(req)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "prompt_id": req.prompt_id,
            "prompt_version": req.prompt_version,
            "prompt_sha256": req.prompt_sha256(),
            "model": resp.model,
            "input_tokens": resp.input_tokens,
            "output_tokens": resp.output_tokens,
            "cost_usd_estimate": resp.cost_usd_estimate,
            "raw_text": resp.raw_text,
        }
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return resp
