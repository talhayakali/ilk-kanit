"""HTTP connections pinned to a vetted IP address (DNS-rebinding protection, ADR 0008).

The socket is opened to the pinned IP; the hostname is still used for the ``Host``
header and, for HTTPS, for SNI and certificate verification. ``http.client`` never
reads proxy environment variables (unlike ``urllib.request``), and these classes
never call ``set_tunnel``, so no proxy is ever used.
"""

from __future__ import annotations

import http.client
import socket
import ssl


class PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host: str, port: int, *, pinned_ip: str, timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self.pinned_ip = pinned_ip

    def connect(self) -> None:
        self.sock = socket.create_connection((self.pinned_ip, self.port), self.timeout)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(
        self,
        host: str,
        port: int,
        *,
        pinned_ip: str,
        timeout: float,
        context: ssl.SSLContext,
    ) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self.pinned_ip = pinned_ip
        self.tls_context = context

    def connect(self) -> None:
        raw = socket.create_connection((self.pinned_ip, self.port), self.timeout)
        raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = raw  # visible to the watchdog during the TLS handshake
        # Certificate and SNI are checked against the hostname, not the pinned IP.
        self.sock = self.tls_context.wrap_socket(raw, server_hostname=self.host)


def default_ssl_context() -> ssl.SSLContext:
    """System CA store, hostname checking on, TLS 1.2+."""
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx
