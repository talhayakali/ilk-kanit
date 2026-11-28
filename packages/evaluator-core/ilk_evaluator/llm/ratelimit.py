"""Rate-limit handling for LLM provider calls only.

On HTTP 429 the call is retried at most ``MAX_RATE_LIMIT_RETRIES`` times, waiting as
long as the provider asks (``Retry-After`` or equivalent). Waits longer than
``MAX_WAIT_SECONDS`` (e.g. a daily quota) are not waited out; the error is raised.

This applies to our own calls to LLM providers. Requests to candidates' servers are
never retried (ADR 0009).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from email.utils import parsedate_to_datetime

from ilk_evaluator.llm.types import LLMError

MAX_RATE_LIMIT_RETRIES = 3
MAX_WAIT_SECONDS = 120.0
DEFAULT_WAITS = (2.0, 5.0, 15.0)


class RateLimitedError(LLMError):
    """The provider answered 429 (too many requests)."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


_DURATION_RE = re.compile(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m(?!s))?(?:(\d+(?:\.\d+)?)s)?$")
_MS_RE = re.compile(r"(\d+(?:\.\d+)?)ms$")


def parse_duration(value: str) -> float | None:
    """'7.66s', '2m59.56s', '1h2m', '250ms' -> seconds."""
    v = value.strip()
    ms = _MS_RE.fullmatch(v)
    if ms:
        return float(ms.group(1)) / 1000
    m = _DURATION_RE.fullmatch(v)
    if not m or not any(m.groups()):
        return None
    h, mi, s = (float(g) if g else 0.0 for g in m.groups())
    return h * 3600 + mi * 60 + s


def retry_after_from_headers(
    headers: Mapping[str, str], now: Callable[[], float] = time.time
) -> float | None:
    """Seconds to wait, from ``Retry-After`` (seconds or HTTP date), Groq's
    ``x-ratelimit-reset-*`` durations, or OpenRouter's ``X-RateLimit-Reset`` (epoch ms)."""
    h = {k.lower(): v for k, v in headers.items()}
    raw = h.get("retry-after")
    if raw:
        try:
            return max(0.0, float(raw))
        except ValueError:
            try:
                return max(0.0, parsedate_to_datetime(raw).timestamp() - now())
            except (TypeError, ValueError):
                pass
    waits = [
        d
        for key in ("x-ratelimit-reset-requests", "x-ratelimit-reset-tokens")
        if (d := parse_duration(h.get(key, ""))) is not None
    ]
    if waits:
        return max(waits)
    reset = h.get("x-ratelimit-reset")
    if reset:
        try:
            value = float(reset)
        except ValueError:
            return None
        if value > 1e12:  # epoch milliseconds
            return max(0.0, value / 1000 - now())
        return max(0.0, value)
    return None


def call_with_rate_limit[T](
    fn: Callable[[], T],
    *,
    sleep: Callable[[float], None] = time.sleep,
    max_retries: int = MAX_RATE_LIMIT_RETRIES,
    max_wait: float = MAX_WAIT_SECONDS,
) -> T:
    for attempt in range(max_retries + 1):
        try:
            return fn()
        except RateLimitedError as exc:
            if attempt == max_retries:
                raise
            wait = exc.retry_after
            if wait is None:
                wait = DEFAULT_WAITS[min(attempt, len(DEFAULT_WAITS) - 1)]
            if wait > max_wait:
                raise RateLimitedError(
                    f"{exc} (provider asks to wait {wait:.0f}s; not waiting)", wait
                ) from exc
            sleep(wait)
    raise AssertionError("unreachable")  # pragma: no cover
