"""Run a suite against a base URL and score it per category.

Each scenario runs its steps in order; the first failing step fails the scenario and
skips the rest of it. Variables captured in a scenario are local to it.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import re
import socket
import ssl
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from ilk_conformance.jsonvalue import (
    UnknownVariable,
    json_contains,
    json_equal,
    resolve_pointer,
    substitute,
    substitute_path,
)
from ilk_conformance.safety import (
    Limits,
    PinnedTarget,
    Resolver,
    parse_target,
    resolve_and_pin,
    system_resolver,
)
from ilk_conformance.suite import ConcurrentStep, Expect, HttpRequest, RequestStep, Suite
from ilk_conformance.transport import (
    PinnedHTTPConnection,
    PinnedHTTPSConnection,
    default_ssl_context,
)

INTERNAL_BODY_LIMIT = 2048
_TOKEN_RE = re.compile(r"[\x21-\x7e]+")
USER_AGENT = "ilk-conformance/0.1"


class _Abort(Exception):
    """A suite-wide budget was exhausted."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class StepFailed(Exception):
    pass


@dataclass(frozen=True)
class Response:
    status: int | None  # None on transport error
    body: bytes = b""
    error: str | None = None
    elapsed: float = 0.0

    def json(self) -> Any:
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise StepFailed("response body is not JSON") from None


@dataclass
class CategoryResult:
    id: str
    weight: int
    critical: bool
    passed: int = 0
    total: int = 0

    @property
    def score(self) -> float:
        return self.passed / self.total if self.total else 0.0


@dataclass
class Failure:
    scenario_id: str
    category: str
    step_index: int
    message: str
    request: dict[str, Any] | None = None
    expected: dict[str, Any] | None = None
    actual: dict[str, Any] | None = None


@dataclass
class Report:
    template_id: str
    template_version: str
    categories: list[CategoryResult]
    failures: list[Failure] = field(default_factory=list)
    request_count: int = 0
    duration_seconds: float = 0.0
    aborted: str | None = None

    @property
    def total_score(self) -> float:
        return round(sum(c.weight * c.score for c in self.categories), 2)

    @property
    def critical_failed(self) -> list[str]:
        return [c.id for c in self.categories if c.critical and c.passed < c.total]

    def category(self, category_id: str) -> CategoryResult:
        for c in self.categories:
            if c.id == category_id:
                return c
        raise KeyError(category_id)

    def public_view(self) -> dict[str, Any]:
        """Safe to show the candidate: no scenarios, steps, paths, bodies or expectations."""
        return {
            "template_id": self.template_id,
            "template_version": self.template_version,
            "total_score": self.total_score,
            "categories": [
                {
                    "id": c.id,
                    "passed": c.passed,
                    "total": c.total,
                    "score": round(c.score, 4),
                }
                for c in self.categories
            ],
            "critical_failed": self.critical_failed,
            "duration_seconds": round(self.duration_seconds, 3),
            "completed": self.aborted is None,
        }

    def internal_view(self) -> dict[str, Any]:
        """Platform-only detail for debugging and review."""
        return {
            **self.public_view(),
            "aborted": self.aborted,
            "request_count": self.request_count,
            "failures": [
                {
                    "scenario_id": f.scenario_id,
                    "category": f.category,
                    "step_index": f.step_index,
                    "message": f.message,
                    "request": f.request,
                    "expected": f.expected,
                    "actual": f.actual,
                }
                for f in self.failures
            ],
        }


def _truncate(body: bytes) -> str:
    text = body[:INTERNAL_BODY_LIMIT].decode("utf-8", errors="replace")
    return text + ("…[truncated]" if len(body) > INTERNAL_BODY_LIMIT else "")


class _Session:
    def __init__(
        self,
        pinned: PinnedTarget,
        token: str | None,
        token_header: str,
        limits: Limits,
        ssl_context: ssl.SSLContext,
        clock: Callable[[], float],
    ) -> None:
        self.pinned = pinned
        self.target = pinned.target
        self.token = token
        self.token_header = token_header
        self.limits = limits
        self.ssl_context = ssl_context
        self.clock = clock
        self.started = clock()
        self.deadline = self.started + limits.total_timeout
        self.request_count = 0
        self._count_lock = threading.Lock()

    def reserve(self, n: int) -> None:
        if self.clock() >= self.deadline:
            raise _Abort("time_budget")
        with self._count_lock:
            if self.request_count + n > self.limits.max_requests:
                raise _Abort("request_cap")
            self.request_count += n

    def timeout(self) -> float:
        """Wall-clock allowance for the next request: per-request limit, capped by the suite."""
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise _Abort("time_budget")
        return min(self.limits.request_timeout, remaining)

    def new_connection(self, timeout: float) -> http.client.HTTPConnection:
        """An unconnected connection to the pinned IP (no DNS lookup here)."""
        if self.target.scheme == "https":
            return PinnedHTTPSConnection(
                self.target.host,
                self.target.port,
                pinned_ip=self.pinned.ip,
                timeout=timeout,
                context=self.ssl_context,
            )
        return PinnedHTTPConnection(
            self.target.host, self.target.port, pinned_ip=self.pinned.ip, timeout=timeout
        )

    def exchange(
        self,
        conn: http.client.HTTPConnection,
        req: HttpRequest,
        path: str,
        body: Any,
    ) -> Response:
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json", "Connection": "close"}
        data: bytes | None = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if req.uses_token and self.token is not None:
            headers[self.token_header] = self.token
        t0 = time.perf_counter()
        conn.request(req.method, self.target.base_path + path, body=data, headers=headers)
        resp = conn.getresponse()  # http.client never follows redirects
        payload = resp.read(self.limits.max_body_bytes + 1)
        elapsed = time.perf_counter() - t0
        if len(payload) > self.limits.max_body_bytes:
            return Response(resp.status, payload, "response body too large", elapsed)
        return Response(resp.status, payload, None, elapsed)

    def perform(self, req: HttpRequest, path: str, body: Any) -> Response:
        timeout = self.timeout()
        conn = self.new_connection(timeout)
        dog = _Watchdog(conn, timeout)
        try:
            conn.connect()
            return self.exchange(conn, req, path, body)
        except _TRANSPORT_ERRORS as exc:
            return _transport_failure(exc, dog)
        finally:
            dog.cancel()
            conn.close()


_TRANSPORT_ERRORS = (OSError, http.client.HTTPException, ValueError, AttributeError)


class _Watchdog:
    """Closes the connection's socket when the wall-clock allowance runs out.

    Socket timeouts apply to each read separately, so a server trickling one byte at a
    time could otherwise hold a request (and the whole suite) almost indefinitely.
    """

    def __init__(self, conn: http.client.HTTPConnection, seconds: float) -> None:
        self.conn = conn
        self.fired = False
        self._timer = threading.Timer(seconds, self._fire)
        self._timer.daemon = True
        self._timer.start()

    def _fire(self) -> None:
        self.fired = True
        sock = self.conn.sock
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                sock.close()

    def cancel(self) -> None:
        self._timer.cancel()


def _transport_failure(exc: BaseException, dog: _Watchdog) -> Response:
    if dog.fired or isinstance(exc, TimeoutError):
        return Response(None, error="request timed out")
    return Response(None, error=f"request failed: {type(exc).__name__}: {exc}")


def _check_expect(expect: Expect, resp: Response, variables: dict[str, Any]) -> None:
    if resp.status is None:
        raise StepFailed(resp.error or "no response")
    if resp.error is not None:
        raise StepFailed(resp.error)
    if 300 <= resp.status < 400:
        raise StepFailed(f"redirect ({resp.status}) not followed")
    if expect.status is not None and resp.status != expect.status:
        raise StepFailed(f"status {resp.status} != expected {expect.status}")
    needs_json = any(
        x is not None
        for x in (
            expect.error_code,
            expect.json_equals_at,
            expect.json_subset,
            expect.json_length_at,
            expect.capture,
        )
    )
    if not needs_json:
        return
    body = resp.json()
    if expect.error_code is not None:
        got = body.get("error") if isinstance(body, dict) else None
        if got != expect.error_code:
            raise StepFailed(f"error {got!r} != expected {expect.error_code!r}")
    try:
        for pointer, want in (expect.json_equals_at or {}).items():
            want = substitute(want, variables)
            got = resolve_pointer(body, pointer)
            if not json_equal(got, want):
                raise StepFailed(f"value at {pointer} differs")
        if expect.json_subset is not None and not json_contains(
            body, substitute(expect.json_subset, variables)
        ):
            raise StepFailed("body does not contain expected subset")
        for pointer, length in (expect.json_length_at or {}).items():
            got = resolve_pointer(body, pointer)
            if not isinstance(got, list) or len(got) != length:
                raise StepFailed(f"length at {pointer} differs")
        for name, pointer in (expect.capture or {}).items():
            variables[name] = resolve_pointer(body, pointer)
    except KeyError as exc:
        raise StepFailed(f"missing JSON value at {exc.args[0]}") from None


def _run_request_step(
    session: _Session, step: RequestStep, variables: dict[str, Any]
) -> tuple[dict[str, Any], Response]:
    path = substitute_path(step.request.path, variables)
    body = substitute(step.request.body, variables)
    sent = {"method": step.request.method, "path": path, "body": body}
    session.reserve(1)
    resp = session.perform(step.request, path, body)
    return sent, resp


def _run_concurrent_step(
    session: _Session, step: ConcurrentStep, variables: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, int]]:
    prepared = [
        (r, substitute_path(r.path, variables), substitute(r.body, variables))
        for r in step.requests
    ]
    session.reserve(len(prepared))
    workers = max(1, min(step.parallelism, session.limits.max_concurrency, len(prepared)))
    barrier = threading.Barrier(workers)

    def one(item: tuple[HttpRequest, str, Any]) -> Response:
        req, path, body = item
        timeout = session.timeout()
        conn = session.new_connection(timeout)
        try:
            dog = _Watchdog(conn, timeout)
            try:
                conn.connect()
            except _TRANSPORT_ERRORS as exc:
                return _transport_failure(exc, dog)
            finally:
                dog.cancel()
            # Release all requests as close together as possible.
            with contextlib.suppress(threading.BrokenBarrierError):
                barrier.wait(timeout=2.0)
            remaining = max(0.001, session.deadline - session.clock())
            dog = _Watchdog(conn, min(timeout, remaining))
            try:
                return session.exchange(conn, req, path, body)
            except _TRANSPORT_ERRORS as exc:
                return _transport_failure(exc, dog)
            finally:
                dog.cancel()
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        responses = list(pool.map(one, prepared))
    counts: dict[str, int] = {}
    for r in responses:
        key = str(r.status) if r.status is not None and r.error is None else "error"
        counts[key] = counts.get(key, 0) + 1
    sent = {"concurrent": [{"method": r.method, "path": p, "body": b} for r, p, b in prepared]}
    return sent, counts


def run_suite(
    suite: Suite,
    base_url: str,
    *,
    token: str | None,
    limits: Limits | None = None,
    allow_insecure_localhost: bool = False,
    resolver: Resolver = system_resolver,
    ssl_context: ssl.SSLContext | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> Report:
    """Run ``suite`` against ``base_url``.

    The host is resolved exactly once; every address is vetted and one is pinned for
    the whole run (ADR 0008). Raises ``TargetRefused`` before sending anything if the
    target is not allowed. ``resolver`` and ``ssl_context`` are injectable for tests.
    """
    limits = limits or Limits()
    if token is not None and not _TOKEN_RE.fullmatch(token):
        # Never echo the token: it would end up in logs and tracebacks.
        raise ValueError("test token must be non-empty visible ASCII (no spaces or control chars)")
    target = parse_target(base_url, allow_insecure_localhost=allow_insecure_localhost)
    pinned = resolve_and_pin(target, resolver)
    context = ssl_context or default_ssl_context()
    session = _Session(pinned, token, suite.test_token_header, limits, context, clock)
    results = {c.id: CategoryResult(c.id, c.weight, c.critical) for c in suite.categories}
    report = Report(suite.template_id, suite.template_version, list(results.values()))

    for scenario in suite.scenarios:
        result = results[scenario.category]
        result.total += 1
        if report.aborted is not None:
            report.failures.append(
                Failure(scenario.id, scenario.category, 0, f"not run: {report.aborted}")
            )
            continue
        variables: dict[str, Any] = {}
        failure: Failure | None = None
        for index, step in enumerate(scenario.steps):
            sent: dict[str, Any] | None = None
            try:
                if isinstance(step, RequestStep):
                    sent, resp = _run_request_step(session, step, variables)
                    try:
                        _check_expect(step.expect, resp, variables)
                    except StepFailed as exc:
                        failure = Failure(
                            scenario.id,
                            scenario.category,
                            index,
                            str(exc),
                            sent,
                            step.expect.to_dict(),
                            {
                                "status": resp.status,
                                "error": resp.error,
                                "body": _truncate(resp.body),
                            },
                        )
                else:
                    sent, counts = _run_concurrent_step(session, step, variables)
                    want = {k: v for k, v in step.status_counts.items() if v}
                    if counts != want:
                        failure = Failure(
                            scenario.id,
                            scenario.category,
                            index,
                            "status counts differ",
                            sent,
                            {"status_counts": want},
                            {"status_counts": counts},
                        )
            except UnknownVariable as exc:
                failure = Failure(
                    scenario.id, scenario.category, index, f"unknown variable {exc.args[0]!r}", sent
                )
            except _Abort as exc:
                report.aborted = exc.reason
                failure = Failure(
                    scenario.id, scenario.category, index, f"aborted: {exc.reason}", sent
                )
            if failure is not None:
                break
        if failure is None:
            result.passed += 1
        else:
            report.failures.append(failure)

    report.request_count = session.request_count
    report.duration_seconds = clock() - session.started
    return report
