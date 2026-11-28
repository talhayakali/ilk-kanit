from __future__ import annotations

import ipaddress

import pytest

from ilk_conformance.runner import run_suite
from ilk_conformance.safety import (
    TargetRefused,
    is_forbidden_ip,
    parse_target,
    resolve_and_pin,
)
from ilk_conformance.suite import Expect
from tests.helpers import get, one_category_suite, scenario

SUITE = one_category_suite(scenario("s", get("/health", Expect(status=200))))


def public_resolver(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000",  # http without the local flag
        "http://example.com",
        "https://10.0.0.1",
        "https://169.254.169.254",
        "https://[::1]",
        "https://100.64.0.1",
        "https://127.0.0.1",
        "https://192.168.1.10",
        "https://172.16.0.1",
        "https://0.0.0.0",
        "https://224.0.0.1",
        "https://[fe80::1]",
        "https://[fc00::1]",
        "https://[::ffff:10.0.0.1]",
        "https://[::ffff:127.0.0.1]",
        "https://240.0.0.1",
    ],
)
def test_forbidden_targets_refused_before_any_request(url: str) -> None:
    with pytest.raises(TargetRefused):
        run_suite(SUITE, url, token="t")


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com:8443",
        "ftp://example.com",
        "https://user:pw@example.com",
        "https://example.com/?q=1",
        "https://",
        "https://example.com:99999",
    ],
)
def test_bad_urls_refused(url: str) -> None:
    with pytest.raises(TargetRefused):
        parse_target(url)


def test_https_443_public_is_accepted() -> None:
    t = parse_target("https://Example.com/api/")
    assert (t.scheme, t.host, t.port, t.base_path, t.local) == (
        "https",
        "example.com",
        443,
        "/api",
        False,
    )
    assert resolve_and_pin(t, public_resolver).ip == "93.184.216.34"


def test_any_forbidden_resolved_address_refuses() -> None:
    t = parse_target("https://sneaky.example")
    with pytest.raises(TargetRefused):
        resolve_and_pin(t, lambda h, p: ["93.184.216.34", "10.0.0.5"])
    with pytest.raises(TargetRefused):
        resolve_and_pin(t, lambda h, p: ["2606:4700::1111", "::1"])


def test_resolution_failure_refuses() -> None:
    t = parse_target("https://nowhere.example")

    def boom(host: str, port: int) -> list[str]:
        raise OSError("nxdomain")

    with pytest.raises(TargetRefused):
        resolve_and_pin(t, boom)
    with pytest.raises(TargetRefused):
        resolve_and_pin(t, lambda h, p: [])


def test_local_flag_allows_only_localhost_names() -> None:
    assert parse_target("http://127.0.0.1:8000", allow_insecure_localhost=True).local
    assert parse_target("http://localhost:1234", allow_insecure_localhost=True).local
    with pytest.raises(TargetRefused):
        parse_target("http://10.0.0.1:8000", allow_insecure_localhost=True)
    with pytest.raises(TargetRefused):
        parse_target("http://127.0.0.2", allow_insecure_localhost=True)
    # The flag never unlocks private non-loopback addresses for a local name.
    t = parse_target("http://localhost:1234", allow_insecure_localhost=True)
    with pytest.raises(TargetRefused):
        resolve_and_pin(t, lambda h, p: ["10.0.0.1"])


@pytest.mark.parametrize(
    ("ip", "forbidden"),
    [
        ("8.8.8.8", False),
        ("2606:4700:4700::1111", False),
        ("100.64.0.1", True),
        ("100.127.255.255", True),
        ("169.254.169.254", True),
        ("::ffff:169.254.169.254", True),
        ("::ffff:8.8.8.8", False),
        ("::", True),
        ("ff02::1", True),
        ("198.18.0.1", True),  # benchmarking range, not global
        ("fec0::1", True),  # deprecated site-local
        ("feff::1", True),
    ],
)
def test_is_forbidden_ip(ip: str, forbidden: bool) -> None:
    assert is_forbidden_ip(ipaddress.ip_address(ip)) is forbidden
