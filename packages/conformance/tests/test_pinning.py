"""DNS-rebinding protection: resolve once, vet all, pin, verify TLS by name, no proxy."""

from __future__ import annotations

import ipaddress
import ssl
from collections.abc import Iterator
from typing import Any
from urllib.parse import urlsplit

import pytest
import trustme

from ilk_conformance.runner import Report, run_suite
from ilk_conformance.safety import TargetRefused, is_forbidden_ip, parse_target, resolve_and_pin
from ilk_conformance.suite import Expect
from tests.fakeserver import FakeApp, Reply, serve
from tests.helpers import get, one_category_suite, post, scenario

TOKEN = "tok-123"


def port_of(url: str) -> int:
    port = urlsplit(url).port
    assert port is not None
    return port


def problems(report: Report) -> list[str]:
    view = report.internal_view()
    return [f["message"] for f in view.get("errors", []) + view["failures"]]


class RebindingResolver:
    """First answer public-looking (here: loopback, allowed by the local flag), later
    answers point at a private address, like a hostile DNS server would."""

    def __init__(self, first: list[str], later: list[str]) -> None:
        self.first, self.later = first, later
        self.calls = 0

    def __call__(self, host: str, port: int) -> list[str]:
        self.calls += 1
        return self.first if self.calls == 1 else self.later


@pytest.fixture
def app() -> FakeApp:
    a = FakeApp()
    a.route("GET", "/item", Reply(200, {"ok": True}))
    a.route("POST", "/item", Reply(201, {"ok": True}))
    return a


def test_resolver_called_once_and_every_request_hits_pinned_ip(app: FakeApp) -> None:
    resolver = RebindingResolver(["127.0.0.1"], ["10.0.0.1"])
    steps = [get("/item", Expect(status=200)) for _ in range(5)] + [post("/item", {"a": 1})]
    suite = one_category_suite(scenario("s1", *steps), scenario("s2", get("/item")))
    with serve(app) as url:
        base = f"http://localhost:{port_of(url)}"
        report = run_suite(
            suite, base, token=TOKEN, allow_insecure_localhost=True, resolver=resolver
        )
    assert resolver.calls == 1
    assert report.total_score == 100.0
    assert len(app.seen) == 7  # all reached the pinned 127.0.0.1 listener
    assert {s.headers["Host"] for s in app.seen} == {f"localhost:{port_of(url)}"}


def test_mixed_public_and_private_answer_refuses_run() -> None:
    t = parse_target("https://candidate.example")
    with pytest.raises(TargetRefused):
        resolve_and_pin(t, lambda h, p: ["93.184.216.34", "10.1.2.3"])
    suite = one_category_suite(scenario("s", get("/item")))
    with pytest.raises(TargetRefused):
        run_suite(
            suite,
            "https://candidate.example",
            token=TOKEN,
            resolver=lambda h, p: ["93.184.216.34", "169.254.169.254"],
        )


def test_pin_prefers_ipv4() -> None:
    t = parse_target("https://candidate.example")
    pinned = resolve_and_pin(t, lambda h, p: ["2606:4700::1111", "93.184.216.34"])
    assert pinned.ip == "93.184.216.34"
    assert pinned.addresses == ("2606:4700::1111", "93.184.216.34")
    assert resolve_and_pin(t, lambda h, p: ["2606:4700::1111"]).ip == "2606:4700::1111"


def test_invalid_resolver_output_refused() -> None:
    t = parse_target("https://candidate.example")
    with pytest.raises(TargetRefused):
        resolve_and_pin(t, lambda h, p: ["not-an-ip"])


@pytest.mark.parametrize(
    "ip",
    [
        "0.0.0.0",
        "0.1.2.3",  # 0.0.0.0/8
        "0.255.255.255",
        "64:ff9b::808:808",  # NAT64 (even of a public IPv4)
        "64:ff9b::a00:1",  # NAT64 of 10.0.0.1
        "64:ff9b:1::1",  # local-use NAT64
        "2002:a00:1::",  # 6to4 embedding 10.0.0.1
        "2002:a9fe:a9fe::",  # 6to4 embedding 169.254.169.254
        "2002:7f00:1::",  # 6to4 embedding 127.0.0.1
        "::ffff:0.1.2.3",  # IPv4-mapped 0.0.0.0/8
        "::ffff:100.64.0.1",  # IPv4-mapped CGNAT
        "::ffff:169.254.169.254",
        "::ffff:192.168.1.1",
        "::127.0.0.1",  # IPv4-compatible (deprecated)
        "fec0::1",
        "fe80::1",
        "fd00::1",
        "::1",
        "::",
    ],
)
def test_new_blocklist_ranges(ip: str) -> None:
    assert is_forbidden_ip(ipaddress.ip_address(ip))
    t = parse_target("https://candidate.example")
    with pytest.raises(TargetRefused):
        resolve_and_pin(t, lambda h, p: [ip])


@pytest.mark.parametrize("ip", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111"])
def test_public_addresses_allowed(ip: str) -> None:
    assert not is_forbidden_ip(ipaddress.ip_address(ip))


# --- TLS: pinning must not weaken certificate verification -------------------------------


@pytest.fixture(scope="module")
def ca() -> trustme.CA:
    return trustme.CA()


def server_context(ca: trustme.CA, name: str) -> ssl.SSLContext:
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ca.issue_cert(name).configure_cert(ctx)
    return ctx


def client_context(ca: trustme.CA) -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ca.configure_trust(ctx)
    return ctx


@pytest.fixture
def tls_url(app: FakeApp, ca: trustme.CA, request: pytest.FixtureRequest) -> Iterator[str]:
    cert_name: str = getattr(request, "param", "candidate.test")
    with serve(app, tls=server_context(ca, cert_name)) as url:
        yield url


def run_tls(url: str, ca: trustme.CA, **kw: Any) -> Report:
    suite = one_category_suite(scenario("s1", get("/item", Expect(status=200))))
    return run_suite(
        suite,
        f"https://candidate.test:{port_of(url)}",
        token=TOKEN,
        allow_insecure_localhost=True,
        resolver=lambda h, p: ["127.0.0.1"],
        ssl_context=client_context(ca),
        **kw,
    )


def test_tls_verified_against_hostname_when_pinned(
    app: FakeApp, tls_url: str, ca: trustme.CA
) -> None:
    report = run_tls(tls_url, ca)
    assert report.total_score == 100.0, problems(report)
    assert app.seen[0].headers["Host"] == f"candidate.test:{port_of(tls_url)}"


@pytest.mark.parametrize("tls_url", ["someone-else.test"], indirect=True)
def test_tls_fails_for_certificate_of_another_name(
    app: FakeApp, tls_url: str, ca: trustme.CA
) -> None:
    report = run_tls(tls_url, ca)
    assert report.category("main").passed == 0
    assert app.seen == []
    assert any("certificate" in m.lower() or "ssl" in m.lower() for m in problems(report))


def test_tls_fails_without_trusting_the_ca(app: FakeApp, tls_url: str, ca: trustme.CA) -> None:
    suite = one_category_suite(scenario("s1", get("/item", Expect(status=200))))
    report = run_suite(
        suite,
        f"https://candidate.test:{port_of(tls_url)}",
        token=TOKEN,
        allow_insecure_localhost=True,
        resolver=lambda h, p: ["127.0.0.1"],
    )  # default context: system CAs only
    assert report.category("main").passed == 0
    assert app.seen == []


# --- proxies ------------------------------------------------------------------------------


def test_proxy_environment_variables_are_ignored(
    app: FakeApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy_app = FakeApp()
    with serve(proxy_app) as proxy_url, serve(app) as url:
        for var in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
            monkeypatch.setenv(var, proxy_url)
        monkeypatch.delenv("NO_PROXY", raising=False)
        monkeypatch.delenv("no_proxy", raising=False)
        suite = one_category_suite(scenario("s1", get("/item", Expect(status=200))))
        report = run_suite(suite, url, token=TOKEN, allow_insecure_localhost=True)
    assert report.total_score == 100.0
    assert proxy_app.seen == []
    assert len(app.seen) == 1


def test_proxy_ignored_for_https_too(
    app: FakeApp, tls_url: str, ca: trustme.CA, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy_app = FakeApp()
    with serve(proxy_app) as proxy_url:
        monkeypatch.setenv("HTTPS_PROXY", proxy_url)
        monkeypatch.setenv("https_proxy", proxy_url)
        report = run_tls(tls_url, ca)
    assert report.total_score == 100.0
    assert proxy_app.seen == []
