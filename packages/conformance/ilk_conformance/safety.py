"""SSRF and resource protections for black-box testing (ADR 0008).

Rules:
- only ``https://`` targets on port 443; plain ``http://`` (and any port) only when
  ``allow_insecure_localhost`` is set *and* the host is ``127.0.0.1`` or ``localhost``;
- every request resolves the host first, and if *any* resolved address is private,
  loopback, link-local, multicast, reserved, unspecified, CGNAT, or not globally
  routable (including IPv4-mapped IPv6 forms), the request is refused;
- redirects are never followed (handled by the runner).
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})
CGNAT = ipaddress.IPv4Network("100.64.0.0/10")
IPV6_SITE_LOCAL = ipaddress.IPv6Network("fec0::/10")  # deprecated, but not public

Resolver = Callable[[str, int], list[str]]
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class TargetRefused(Exception):
    """The target URL or one of its resolved addresses is not allowed."""


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    base_path: str  # no trailing slash
    local: bool  # allowed under allow_insecure_localhost


@dataclass(frozen=True)
class Limits:
    request_timeout: float = 5.0
    total_timeout: float = 120.0
    max_requests: int = 1000
    max_body_bytes: int = 256 * 1024
    max_concurrency: int = 16


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


def parse_target(base_url: str, *, allow_insecure_localhost: bool = False) -> Target:
    parts = urlsplit(base_url)
    host = parts.hostname
    if not host:
        raise TargetRefused("base URL has no host")
    if parts.username is not None or parts.password is not None:
        raise TargetRefused("credentials in URL are not allowed")
    if parts.query or parts.fragment:
        raise TargetRefused("base URL must not have a query or fragment")
    try:
        port = parts.port
    except ValueError:
        raise TargetRefused("invalid port") from None
    host = host.lower()
    local = allow_insecure_localhost and host in LOCAL_HOSTS
    scheme = parts.scheme.lower()
    if scheme == "https":
        if port is None:
            port = 443
        if port != 443 and not local:
            raise TargetRefused("only port 443 is allowed")
    elif scheme == "http":
        if not local:
            raise TargetRefused("only https:// targets are allowed")
        if port is None:
            port = 80
    else:
        raise TargetRefused(f"unsupported scheme {scheme!r}")
    return Target(scheme, host, port, parts.path.rstrip("/"), local)


def is_forbidden_ip(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        mapped = ip.ipv4_mapped
        if mapped is not None:
            return is_forbidden_ip(mapped)
    if isinstance(ip, ipaddress.IPv4Address) and ip in CGNAT:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip in IPV6_SITE_LOCAL:
        return True
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def check_resolved(target: Target, resolver: Resolver) -> list[str]:
    """Resolve the target host and refuse if any address is forbidden.

    TODO(security): DNS rebinding. The connection resolves the name again, so a
    hostile DNS server could answer differently between this check and connect().
    Follow-up (ADR 0008): connect to the vetted IP and send Host/SNI separately.
    """
    try:
        addresses = resolver(target.host, target.port)
    except OSError as exc:
        raise TargetRefused(f"cannot resolve {target.host}: {exc}") from None
    if not addresses:
        raise TargetRefused(f"no addresses for {target.host}")
    for raw in addresses:
        ip = ipaddress.ip_address(raw.split("%", 1)[0])
        if is_forbidden_ip(ip) and not (target.local and ip.is_loopback):
            raise TargetRefused(f"{target.host} resolves to a forbidden address ({ip})")
    return addresses
