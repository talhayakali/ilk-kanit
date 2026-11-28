from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator

import pytest

from ilk_conformance.runner import Report, run_suite
from ilk_conformance.safety import Limits
from ilk_conformance.suite import (
    Category,
    ConcurrentStep,
    Expect,
    HttpRequest,
    RequestStep,
    Scenario,
    Suite,
)
from tests.fakeserver import FakeApp, Reply, Seen, serve
from tests.helpers import get, one_category_suite, post, scenario

TOKEN = "tok-123"


@pytest.fixture
def app() -> FakeApp:
    a = FakeApp()
    a.route("GET", "/item", Reply(200, {"id": 7, "name": "x", "tags": ["a", "b"], "ok": True}))
    a.route("GET", "/err", Reply(422, {"error": "TOO_SOON"}))
    a.route("GET", "/text", Reply(200, b"not json"))
    return a


@pytest.fixture
def url(app: FakeApp) -> Iterator[str]:
    with serve(app) as base:
        yield base


def run(suite: Suite, url: str, **kw: object) -> Report:
    return run_suite(suite, url, token=TOKEN, allow_insecure_localhost=True, **kw)  # type: ignore[arg-type]


def single(url: str, step: RequestStep) -> Report:
    return run(one_category_suite(scenario("s1", step)), url)


# --- expectation types --------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "expect", "passes"),
    [
        ("/item", Expect(status=200), True),
        ("/item", Expect(status=201), False),
        ("/err", Expect(status=422, error_code="TOO_SOON"), True),
        ("/err", Expect(error_code="TOO_FAR"), False),
        ("/item", Expect(error_code="TOO_SOON"), False),
        ("/item", Expect(json_equals_at={"/id": 7, "/tags/1": "b"}), True),
        ("/item", Expect(json_equals_at={"/id": 8}), False),
        ("/item", Expect(json_equals_at={"/ok": 1}), False),  # bool is not 1
        ("/item", Expect(json_equals_at={"/missing": 1}), False),
        ("/item", Expect(json_subset={"name": "x", "tags": ["a", "b"]}), True),
        ("/item", Expect(json_subset={"name": "y"}), False),
        ("/item", Expect(json_length_at={"/tags": 2}), True),
        ("/item", Expect(json_length_at={"/tags": 3}), False),
        ("/item", Expect(json_length_at={"/name": 1}), False),  # not an array
        ("/text", Expect(status=200), True),
        ("/text", Expect(json_equals_at={"/a": 1}), False),  # body not JSON
        ("/nope", Expect(status=200), False),
    ],
)
def test_expectations(url: str, path: str, expect: Expect, passes: bool) -> None:
    report = single(url, get(path, expect))
    assert report.category("main").passed == (1 if passes else 0)
    assert report.total_score == (100.0 if passes else 0.0)


def test_capture_and_substitution(app: FakeApp, url: str) -> None:
    def created(seen: Seen) -> Reply:
        return Reply(201, {"id": 41, "echo": json.loads(seen.body)})

    app.route("POST", "/things", created)
    app.route("GET", "/things/41?who=a%20b", Reply(200, {"id": 41}))
    suite = one_category_suite(
        scenario(
            "s1",
            post("/things", {"name": "n"}, Expect(status=201, capture={"tid": "/id"})),
            post(
                "/things",
                {"ref": "{{tid}}", "label": "t-{{tid}}"},
                Expect(json_subset={"echo": {"ref": 41, "label": "t-41"}}),
            ),
            get("/things/{{tid}}?who=a%20b", Expect(json_equals_at={"/id": "{{tid}}"})),
        )
    )
    report = run(suite, url)
    assert report.total_score == 100.0, report.internal_view()


def test_unknown_variable_fails_step(url: str) -> None:
    report = single(url, get("/item/{{nope}}"))
    assert report.category("main").passed == 0
    assert "unknown variable" in report.failures[0].message


def test_first_failure_skips_rest_of_scenario(app: FakeApp, url: str) -> None:
    suite = one_category_suite(
        scenario("s1", get("/item", Expect(status=500)), get("/err")),
    )
    run(suite, url)
    assert [s.path for s in app.seen] == ["/item"]


def test_token_header_only_when_asked(app: FakeApp, url: str) -> None:
    suite = one_category_suite(
        scenario("s1", get("/item", uses_token=True), get("/item")),
    )
    run(suite, url)
    assert app.seen[0].headers.get("X-Test-Token") == TOKEN
    assert "X-Test-Token" not in app.seen[1].headers


# --- concurrency ----------------------------------------------------------------------


def test_concurrent_status_counts(app: FakeApp, url: str) -> None:
    lock = threading.Lock()
    taken = {"done": False}

    def book(_seen: Seen) -> Reply:
        with lock:
            if taken["done"]:
                return Reply(409, {"error": "SLOT_TAKEN"})
            taken["done"] = True
            return Reply(201, {"id": 1})

    app.route("POST", "/book", book)
    reqs = tuple(HttpRequest("POST", "/book", body={"u": i}) for i in range(10))
    ok = one_category_suite(
        Scenario("c", "main", (ConcurrentStep(10, reqs, {"201": 1, "409": 9}),))
    )
    assert run(ok, url).total_score == 100.0
    taken["done"] = False
    bad = one_category_suite(
        Scenario("c", "main", (ConcurrentStep(10, reqs, {"201": 2, "409": 8}),))
    )
    report = run(bad, url)
    assert report.total_score == 0.0
    assert report.failures[0].actual == {"status_counts": {"201": 1, "409": 9}}


def test_concurrent_requests_overlap(app: FakeApp, url: str) -> None:
    active = {"now": 0, "max": 0}
    lock = threading.Lock()

    def slow(_seen: Seen) -> Reply:
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        time.sleep(0.1)
        with lock:
            active["now"] -= 1
        return Reply(200, {})

    app.route("GET", "/slow", slow)
    reqs = tuple(HttpRequest("GET", "/slow") for _ in range(8))
    run(one_category_suite(Scenario("c", "main", (ConcurrentStep(8, reqs, {"200": 8}),))), url)
    assert active["max"] >= 4


# --- scoring and views -----------------------------------------------------------------


def make_scored_suite() -> Suite:
    return Suite(
        template_id="T-01",
        template_version="0.0.1",
        seed=1,
        categories=(Category("a", 60), Category("b", 25), Category("crit", 15, critical=True)),
        scenarios=(
            Scenario("a1", "a", (get("/item", Expect(status=200)),)),
            Scenario("a2", "a", (get("/item", Expect(status=200)),)),
            Scenario("a3", "a", (get("/err", Expect(status=200)),)),
            Scenario("b1", "b", (get("/item", Expect(status=200)),)),
            Scenario("c1", "crit", (get("/item", Expect(status=200)),)),
            Scenario("c2", "crit", (get("/err", Expect(json_equals_at={"/error": "SECRET"})),)),
        ),
    )


def test_scoring_and_critical(url: str) -> None:
    report = run(make_scored_suite(), url)
    assert report.category("a").passed == 2 and report.category("a").total == 3
    assert report.total_score == round(60 * 2 / 3 + 25 + 15 * 0.5, 2)
    assert report.critical_failed == ["crit"]


def test_all_pass_has_no_critical_failures(url: str) -> None:
    suite = one_category_suite(scenario("s", get("/item", Expect(status=200))), critical=True)
    report = run(suite, url)
    assert report.total_score == 100.0 and report.critical_failed == []


def test_public_view_leaks_nothing(url: str) -> None:
    report = run(make_scored_suite(), url)
    public = json.dumps(report.public_view())
    for secret in ("a1", "a3", "c2", "/item", "/err", "SECRET", "TOO_SOON", "step", "expect"):
        assert secret not in public, secret
    assert set(report.public_view()) == {
        "template_id",
        "template_version",
        "status",
        "total_score",
        "categories",
        "critical_failed",
        "duration_seconds",
    }
    assert set(report.public_view()["categories"][0]) == {
        "id",
        "passed",
        "total",
        "errors",
        "score",
    }


def test_internal_view_details_and_truncation(app: FakeApp, url: str) -> None:
    app.route("GET", "/big", Reply(500, b"x" * 5000))
    report = run(one_category_suite(scenario("s1", get("/big", Expect(status=200)))), url)
    failure = report.internal_view()["failures"][0]
    assert failure["scenario_id"] == "s1"
    assert failure["request"] == {"method": "GET", "path": "/big", "body": None}
    assert failure["expected"] == {"status": 200}
    assert failure["actual"]["status"] == 500
    assert len(failure["actual"]["body"].encode()) <= 2048 + len("…[truncated]".encode())
    assert report.internal_view()["request_count"] == 1


# --- protections -------------------------------------------------------------------------


def test_redirect_not_followed(app: FakeApp, url: str) -> None:
    app.route("GET", "/moved", Reply(302, {}, headers={"Location": "/item"}))
    report = single(url, get("/moved", Expect(status=302)))
    assert report.total_score == 0.0
    assert "redirect" in report.failures[0].message
    assert [s.path for s in app.seen] == ["/moved"]


def test_request_timeout(app: FakeApp, url: str) -> None:
    app.route("GET", "/slow", Reply(200, {}, delay=1.0))
    suite = one_category_suite(scenario("s1", get("/slow", Expect(status=200))))
    t0 = time.monotonic()
    report = run(suite, url, limits=Limits(request_timeout=0.2))
    assert time.monotonic() - t0 < 0.9
    assert report.status == "inconclusive" and report.total_score is None
    assert report.failures[0].kind == "error"
    assert "timed out" in report.failures[0].message.lower()


def test_response_size_limit(app: FakeApp, url: str) -> None:
    app.route("GET", "/big", Reply(200, b"[" + b"1," * 200 + b"1]"))
    report = run(
        one_category_suite(scenario("s1", get("/big", Expect(status=200)))),
        url,
        limits=Limits(max_body_bytes=100),
    )
    assert report.total_score == 0.0
    assert "too large" in report.failures[0].message


def test_request_cap_stops_suite(app: FakeApp, url: str) -> None:
    scenarios = [scenario(f"s{i}", get("/item"), get("/item")) for i in range(4)]
    report = run(one_category_suite(*scenarios), url, limits=Limits(max_requests=3))
    assert report.aborted == "request_cap"
    assert len(app.seen) == 3
    assert report.request_count == 3
    assert report.category("main").passed == 1
    assert report.category("main").errors == 3  # one aborted, two not run
    assert report.status == "inconclusive"


def test_default_request_cap_is_1000(app: FakeApp, url: str) -> None:
    steps = tuple(get("/item") for _ in range(250))
    scenarios = [Scenario(f"s{i}", "main", steps) for i in range(5)]  # 1,250 requests
    report = run(one_category_suite(*scenarios), url)
    assert Limits().max_requests == 1000
    assert report.aborted == "request_cap"
    assert len(app.seen) == 1000


def test_concurrent_group_counts_against_cap(app: FakeApp, url: str) -> None:
    reqs = tuple(HttpRequest("GET", "/item") for _ in range(5))
    suite = one_category_suite(Scenario("c", "main", (ConcurrentStep(5, reqs, {"200": 5}),)))
    report = run(suite, url, limits=Limits(max_requests=4))
    assert report.aborted == "request_cap" and app.seen == []


def test_time_budget_stops_suite(app: FakeApp, url: str) -> None:
    ticks = iter([0.0, 0.0, 0.5, 0.5, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0])
    scenarios = [scenario(f"s{i}", get("/item")) for i in range(3)]
    report = run(
        one_category_suite(*scenarios),
        url,
        limits=Limits(total_timeout=1.0),
        clock=lambda: next(ticks),
    )
    assert report.aborted == "time_budget"
    assert report.category("main").passed == 1
    assert len(app.seen) == 1


def test_connection_refused_is_step_failure() -> None:
    suite = one_category_suite(scenario("s1", get("/item", Expect(status=200))))
    report = run_suite(suite, "http://127.0.0.1:9", token=TOKEN, allow_insecure_localhost=True)
    assert report.status == "inconclusive" and report.total_score is None
    assert report.failures[0].kind == "error"
    assert report.failures[0].actual is not None
    assert report.failures[0].actual["status"] is None


# --- review fixes -------------------------------------------------------------------------


def test_trickled_body_is_cut_by_wall_clock_timeout(app: FakeApp, url: str) -> None:
    app.route("GET", "/drip", Reply(200, {"x": "y" * 30}, trickle=0.05))  # ~3 s in total
    t0 = time.monotonic()
    report = run(
        one_category_suite(scenario("s1", get("/drip", Expect(status=200)))),
        url,
        limits=Limits(request_timeout=0.5),
    )
    assert time.monotonic() - t0 < 1.5
    assert report.status == "inconclusive"
    assert "timed out" in report.failures[0].message.lower()


def test_trickle_cannot_exceed_suite_budget(app: FakeApp, url: str) -> None:
    app.route("GET", "/drip", Reply(200, {"x": "y" * 30}, trickle=0.05))
    scenarios = [scenario(f"s{i}", get("/drip")) for i in range(5)]
    t0 = time.monotonic()
    report = run(
        one_category_suite(*scenarios), url, limits=Limits(request_timeout=5, total_timeout=1.0)
    )
    assert time.monotonic() - t0 < 2.5
    assert report.aborted == "time_budget"


def test_trickle_in_concurrent_group_is_bounded(app: FakeApp, url: str) -> None:
    app.route("GET", "/drip", Reply(200, {"x": "y" * 30}, trickle=0.05))
    reqs = tuple(HttpRequest("GET", "/drip") for _ in range(4))
    t0 = time.monotonic()
    report = run(
        one_category_suite(Scenario("c", "main", (ConcurrentStep(4, reqs, {"200": 4}),))),
        url,
        limits=Limits(request_timeout=0.5),
    )
    assert time.monotonic() - t0 < 1.5
    assert report.status == "inconclusive"
    assert report.category("main").errors == 1


def test_deeply_nested_json_fails_step_not_run(app: FakeApp, url: str) -> None:
    app.route("GET", "/deep", Reply(200, b"[" * 200_000))
    report = single(url, get("/deep", Expect(json_length_at={"/0": 1})))
    assert report.total_score == 0.0
    assert "not JSON" in report.failures[0].message


@pytest.mark.parametrize("token", ["SECRET\nX: y", "SECRET\r\n", "SECRET\x00"])
def test_invalid_token_rejected_without_leaking(url: str, token: str) -> None:
    with pytest.raises(ValueError) as info:
        run_suite(
            one_category_suite(scenario("s1", get("/item", uses_token=True))),
            url,
            token=token,
            allow_insecure_localhost=True,
        )
    assert "SECRET" not in str(info.value)


def test_report_records_target_url(url: str) -> None:
    report = single(url, get("/item", Expect(status=200)))
    assert report.target == url
    assert report.internal_view()["target"] == url
    assert "target" not in report.public_view()
