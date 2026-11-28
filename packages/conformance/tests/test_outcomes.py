"""No step-level retries; fail vs error; inconclusive runs; whole-suite attempts (ADR 0009)."""

from __future__ import annotations

import json
import socket
import threading
from collections import Counter
from collections.abc import Iterator
from pathlib import Path

import pytest

from ilk_conformance.cli import main
from ilk_conformance.runner import run_suite
from ilk_conformance.suite import ConcurrentStep, Expect, HttpRequest, Scenario
from tests.fakeserver import FakeApp, Reply, Seen, serve
from tests.helpers import get, one_category_suite, post, scenario

TOKEN = "tok-123"


@pytest.fixture
def closing_server() -> Iterator[tuple[str, list[int]]]:
    """Accepts TCP connections and closes them immediately; counts connections."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(16)
    listener.settimeout(0.1)
    accepted = [0]
    stop = threading.Event()

    def loop() -> None:
        while not stop.is_set():
            try:
                conn, _ = listener.accept()
            except OSError:
                continue
            accepted[0] += 1
            conn.close()

    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{listener.getsockname()[1]}", accepted
    stop.set()
    thread.join(timeout=2)
    listener.close()


def test_closed_connection_is_error_and_not_retried(closing_server: tuple[str, list[int]]) -> None:
    url, accepted = closing_server
    suite = one_category_suite(scenario("s1", post("/bookings", {"u": 1}, Expect(status=201))))
    report = run_suite(suite, url, token=TOKEN, allow_insecure_localhost=True)
    assert accepted[0] == 1  # exactly one connection: no retry
    main = report.category("main")
    assert (main.passed, main.errors, main.total) == (0, 1, 1)
    assert report.status == "inconclusive"
    assert report.internal_view()["errors"][0]["scenario_id"] == "s1"
    assert report.internal_view()["failures"] == []


def test_error_rate_above_threshold_is_inconclusive_without_score() -> None:
    app = FakeApp()
    app.route("GET", "/ok", Reply(200, {}))
    app.route("GET", "/drop", Reply(drop=True))
    scenarios = [scenario(f"ok{i}", get("/ok", Expect(status=200))) for i in range(18)]
    scenarios += [scenario(f"drop{i}", get("/drop", Expect(status=200))) for i in range(2)]
    with serve(app) as url:  # 2 / 20 = 10% > 5%
        report = run_suite(
            one_category_suite(*scenarios), url, token=TOKEN, allow_insecure_localhost=True
        )
    assert report.status == "inconclusive"
    assert report.total_score is None
    public = report.public_view()
    assert public["status"] == "inconclusive" and public["total_score"] is None
    assert public["categories"][0]["errors"] == 2


def test_errors_below_threshold_count_as_fail_but_are_listed_separately() -> None:
    app = FakeApp()
    app.route("GET", "/ok", Reply(200, {}))
    app.route("GET", "/bad", Reply(500, {}))
    app.route("GET", "/drop", Reply(drop=True))
    scenarios = [scenario(f"ok{i}", get("/ok", Expect(status=200))) for i in range(28)]
    scenarios.append(scenario("bad", get("/bad", Expect(status=200))))
    scenarios.append(scenario("drop", get("/drop", Expect(status=200))))
    with serve(app) as url:  # 1 / 30 = 3.3% <= 5%
        report = run_suite(
            one_category_suite(*scenarios), url, token=TOKEN, allow_insecure_localhost=True
        )
    assert report.status == "completed"
    main = report.category("main")
    assert (main.passed, main.errors, main.total) == (28, 1, 30)
    assert report.total_score == round(100 * 28 / 30, 2)
    view = report.internal_view()
    assert [f["scenario_id"] for f in view["failures"]] == ["bad"]
    assert [e["scenario_id"] for e in view["errors"]] == ["drop"]
    assert view["failures"][0]["kind"] == "fail" and view["errors"][0]["kind"] == "error"
    public = json.dumps(report.public_view())
    assert "drop" not in public and "bad" not in public


def test_threshold_is_configurable() -> None:
    app = FakeApp()
    app.route("GET", "/ok", Reply(200, {}))
    app.route("GET", "/drop", Reply(drop=True))
    scenarios = [scenario(f"ok{i}", get("/ok")) for i in range(9)] + [scenario("d", get("/drop"))]
    with serve(app) as url:
        strict = run_suite(
            one_category_suite(*scenarios), url, token=TOKEN, allow_insecure_localhost=True
        )
        lenient = run_suite(
            one_category_suite(*scenarios),
            url,
            token=TOKEN,
            allow_insecure_localhost=True,
            max_error_rate=0.2,
        )
    assert strict.status == "inconclusive"
    assert lenient.status == "completed"


def test_second_suite_attempt_after_inconclusive() -> None:
    app = FakeApp()
    calls = Counter[str]()
    lock = threading.Lock()

    def flaky(_seen: Seen) -> Reply:
        with lock:
            calls["n"] += 1
            n = calls["n"]
        return Reply(drop=True) if n <= 3 else Reply(200, {})

    app.route("GET", "/flaky", flaky)
    suite = one_category_suite(
        *[scenario(f"s{i}", get("/flaky", Expect(status=200))) for i in range(3)]
    )
    with serve(app) as url:
        once = run_suite(suite, url, token=TOKEN, allow_insecure_localhost=True)
        calls.clear()
        twice = run_suite(
            suite, url, token=TOKEN, allow_insecure_localhost=True, max_suite_attempts=2
        )
    assert (once.status, once.attempts) == ("inconclusive", 1)
    assert (twice.status, twice.attempts) == ("completed", 2)
    assert twice.total_score == 100.0
    assert twice.internal_view()["attempts"] == 2


def test_both_attempts_inconclusive_stays_inconclusive() -> None:
    app = FakeApp()
    app.route("GET", "/drop", Reply(drop=True))
    suite = one_category_suite(scenario("s", get("/drop")))
    with serve(app) as url:
        report = run_suite(
            suite, url, token=TOKEN, allow_insecure_localhost=True, max_suite_attempts=2
        )
    assert (report.status, report.attempts, report.total_score) == ("inconclusive", 2, None)
    assert len(app.seen) == 2  # one request per attempt, never more


def test_no_post_is_sent_twice_in_a_run() -> None:
    app = FakeApp()
    lock = threading.Lock()
    seen_posts = Counter[str]()

    def maybe_drop(s: Seen) -> Reply:
        with lock:
            seen_posts[s.body.decode()] += 1
            n = sum(seen_posts.values())
        return Reply(drop=True) if n % 3 == 0 else Reply(201, {"id": n})

    app.route("POST", "/bookings", maybe_drop)
    scenarios = [
        scenario(f"s{i}", post("/bookings", {"i": i}, Expect(status=201))) for i in range(30)
    ]
    concurrent = Scenario(
        "c",
        "main",
        (
            ConcurrentStep(
                5,
                tuple(HttpRequest("POST", "/bookings", body={"c": k}) for k in range(5)),
                {"201": 5},
            ),
        ),
    )
    with serve(app) as url:
        run_suite(
            one_category_suite(*scenarios, concurrent),
            url,
            token=TOKEN,
            allow_insecure_localhost=True,
            max_error_rate=1.0,
        )
    assert sum(seen_posts.values()) == 35
    assert max(seen_posts.values()) == 1


def test_transport_error_in_concurrent_group_is_error() -> None:
    app = FakeApp()
    app.route("POST", "/b", Reply(drop=True))
    reqs = tuple(HttpRequest("POST", "/b", body={"k": k}) for k in range(3))
    suite = one_category_suite(Scenario("c", "main", (ConcurrentStep(3, reqs, {"201": 3}),)))
    with serve(app) as url:
        report = run_suite(suite, url, token=TOKEN, allow_insecure_localhost=True)
    assert report.category("main").errors == 1
    assert report.internal_view()["errors"][0]["kind"] == "error"


def test_cli_max_suite_attempts_and_inconclusive_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = FakeApp()
    app.route("GET", "/drop", Reply(drop=True))
    suite_path = tmp_path / "suite.json"
    suite_path.write_text(
        one_category_suite(scenario("s", get("/drop"))).to_json(), encoding="utf-8"
    )
    monkeypatch.setenv("T", "tok")
    out = tmp_path / "r.json"
    with serve(app) as url:
        code = main(
            [
                "run",
                "--suite",
                str(suite_path),
                "--base-url",
                url,
                "--token-env",
                "T",
                "--out",
                str(out),
                "--allow-insecure-localhost",
                "--max-suite-attempts",
                "2",
            ]
        )
    assert code == 3
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["public_view"]["status"] == "inconclusive"
    assert report["internal_view"]["attempts"] == 2
    assert len(app.seen) == 2
