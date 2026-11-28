"""SSRF and resource protections for black-box testing (ADR 0008).

Rules:
- only ``https://`` targets on port 443. With ``allow_insecure_localhost`` (local
  development and CI only): loopback addresses and any https port are allowed, and
  plain ``http://`` is allowed for ``127.0.0.1`` / ``localhost``;
- the host is resolved **once** per run; if *any* resolved address is forbidden (see
  ``is_forbidden_ip``) the run is refused; otherwise one vetted address is **pinned**
  and every request of the run connects to it (no further DNS lookups, so DNS
  rebinding cannot redirect later requests). TLS is still verified against the
  hostname (SNI + certificate), and the ``Host`` header carries the hostname;
- proxy environment variables are never used; redirects are never followed.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost"})

# Ranges blocked in addition to Python's is_private / is_loopback / ... properties.
# Listed explicitly so the policy does not depend on the Python patch version.
BLOCKED_V4 = (
    ipaddress.IPv4Network("0.0.0.0/8"),  # "this network"
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),  # CGNAT
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),  # link-local, cloud metadata
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
BLOCKED_V6 = (
    ipaddress.IPv6Network("::1/128"),
    ipaddress.IPv6Network("64:ff9b::/96"),  # NAT64 (may embed any IPv4)
    ipaddress.IPv6Network("64:ff9b:1::/48"),  # local-use NAT64
    ipaddress.IPv6Network("fc00::/7"),  # unique local
    ipaddress.IPv6Network("fe80::/10"),  # link-local
    ipaddress.IPv6Network("fec0::/10"),  # deprecated site-local
)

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
    local: bool  # allow_insecure_localhost was set (loopback allowed)


@dataclass(frozen=True)
class PinnedTarget:
    target: Target
    ip: str  # the vetted address every request of the run connects to
    addresses: tuple[str, ...]  # everything the single lookup returned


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
    scheme = parts.scheme.lower()
    if scheme == "https":
        if port is None:
            port = 443
        if port != 443 and not allow_insecure_localhost:
            raise TargetRefused("only port 443 is allowed")
    elif scheme == "http":
        if not (allow_insecure_localhost and host in LOCAL_HOSTS):
            raise TargetRefused("only https:// targets are allowed")
        if port is None:
            port = 80
    else:
        raise TargetRefused(f"unsupported scheme {scheme!r}")
    return Target(scheme, host, port, parts.path.rstrip("/"), allow_insecure_localhost)


def is_forbidden_ip(ip: IPAddress) -> bool:
    """The single blocklist: True for anything that is not a plain public unicast address."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:  # ::ffff:a.b.c.d
            return is_forbidden_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and is_forbidden_ip(ip.sixtofour):  # 2002::/16
            return True
        if any(ip in net for net in BLOCKED_V6):
            return True
    elif any(ip in net for net in BLOCKED_V4):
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


def resolve_and_pin(target: Target, resolver: Resolver) -> PinnedTarget:
    """Resolve the host once, refuse if any address is forbidden, pin one vetted address.

    IPv4 is preferred; otherwise the first IPv6 address. The caller must connect only
    to ``PinnedTarget.ip`` for the rest of the run.
    """
    try:
        addresses = resolver(target.host, target.port)
    except OSError as exc:
        raise TargetRefused(f"cannot resolve {target.host}: {exc}") from None
    if not addresses:
        raise TargetRefused(f"no addresses for {target.host}")
    parsed: list[IPAddress] = []
    for raw in addresses:
        try:
            ip = ipaddress.ip_address(raw.split("%", 1)[0])
        except ValueError:
            raise TargetRefused(f"{target.host} resolved to an invalid address") from None
        if is_forbidden_ip(ip) and not (target.local and ip.is_loopback):
            raise TargetRefused(f"{target.host} resolves to a forbidden address ({ip})")
        parsed.append(ip)
    v4 = [ip for ip in parsed if isinstance(ip, ipaddress.IPv4Address)]
    chosen = v4[0] if v4 else parsed[0]
    return PinnedTarget(target, str(chosen), tuple(addresses))
