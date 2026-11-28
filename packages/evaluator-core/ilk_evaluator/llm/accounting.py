"""Budget guard and per-call metadata log.

The log records *metadata only* (time, purpose, prompt id/version, prompt hash, model,
tokens, latency, cost). Prompt and response text are never written (ADR 0010).
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from ilk_evaluator.llm.types import BudgetExceededError, LLMRequest


@dataclass
class Budget:
    """Process-wide cap on spending (USD) and on the number of calls. Thread-safe.

    On the free tier every cost is 0, so the call cap is what stops runaway loops.
    """

    limit_usd: float
    max_calls: int | None = None
    spent_usd: float = 0.0
    calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def check(self) -> None:
        with self._lock:
            if self.spent_usd >= self.limit_usd:
                raise BudgetExceededError(
                    f"LLM budget exhausted: spent ${self.spent_usd:.4f} of ${self.limit_usd:.2f}"
                )
            if self.max_calls is not None and self.calls >= self.max_calls:
                raise BudgetExceededError(f"LLM call cap reached: {self.calls} calls")

    def charge(self, cost_usd: float) -> None:
        with self._lock:
            self.spent_usd += cost_usd
            self.calls += 1


@dataclass(frozen=True)
class CallRecord:
    purpose: str
    prompt_id: str
    prompt_version: str
    prompt_sha256: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd_estimate: float
    attempt: int
    ok: bool
    client: str

    @classmethod
    def for_request(cls, req: LLMRequest, **kw: object) -> CallRecord:
        return cls(
            purpose=req.purpose,
            prompt_id=req.prompt_id,
            prompt_version=req.prompt_version,
            prompt_sha256=req.prompt_sha256(),
            **kw,  # type: ignore[arg-type]
        )


class CallLog:
    """Appends one JSON line per LLM call. Never contains prompt or response text."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def write(self, record: CallRecord) -> None:
        line = {"time": datetime.now(UTC).isoformat(timespec="milliseconds"), **record.__dict__}
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
