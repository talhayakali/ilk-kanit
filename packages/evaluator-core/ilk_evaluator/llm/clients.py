"""LLM clients: Gemini (real), Fake (tests), RecordReplay (deterministic fixtures)."""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from ilk_evaluator.llm.accounting import Budget, CallLog, CallRecord
from ilk_evaluator.llm.config import LLMSettings, load_settings
from ilk_evaluator.llm.types import (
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

_default_budget: Budget | None = None
_default_budget_lock = threading.Lock()


def process_budget(settings: LLMSettings | None = None) -> Budget:
    """The process-wide budget (``ILK_LLM_BUDGET_USD``, default from defaults.toml)."""
    global _default_budget
    with _default_budget_lock:
        if _default_budget is None:
            _default_budget = Budget((settings or load_settings()).budget_usd)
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
        if generate is None:
            key = os.environ.get(API_KEY_ENV)
            if not key:
                raise LLMTransportError(f"{API_KEY_ENV} is not set")
            from google import genai

            client = genai.Client(api_key=key)
            generate = client.models.generate_content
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
        price = self.settings.price_for(self.model)
        last_error = "no attempt made"
        for attempt in range(1, MAX_INVALID_OUTPUT_RETRIES + 2):
            self.budget.check()
            t0 = time.perf_counter()
            try:
                result = self._generate(model=self.model, contents=req.user, config=config)
            except Exception as exc:  # SDK/network errors
                raise LLMTransportError(f"{type(exc).__name__}: {exc}") from exc
            latency_ms = int((time.perf_counter() - t0) * 1000)
            usage = getattr(result, "usage_metadata", None)
            input_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
            output_tokens = int(getattr(usage, "candidates_token_count", 0) or 0) + int(
                getattr(usage, "thoughts_token_count", 0) or 0
            )
            cost = price.cost(input_tokens, output_tokens)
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
