# ADR 0008: SSRF and resource limits for black-box testing

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

The conformance runner sends HTTP requests to a URL the candidate gives us. Without care, that URL could point the platform at its own internal network, cloud metadata endpoints (`169.254.169.254`) or other private services (server-side request forgery), or a hostile server could tie the runner up with slow or huge responses.

## Decision

The runner (`ilk_conformance.safety` and `runner`) enforces:

- **Scheme and port:** `https://` on port 443 only. `http://` and other ports are allowed only with an explicit `allow_insecure_localhost` flag, and only for `127.0.0.1` / `localhost` (local development and CI).
- **Address checks:** before every request the host is resolved; if **any** resolved address is private, loopback, link-local (incl. `169.254.0.0/16`), multicast, reserved, unspecified, CGNAT (`100.64.0.0/10`) or otherwise not globally routable, including IPv6 equivalents (`::1`, `fc00::/7`, `fe80::/10`) and IPv4-mapped forms, the request is refused.
- **No redirects:** a 3xx response fails the step and is never followed.
- **Limits (configurable defaults):** 5 s per request, 120 s per suite, 1,000 requests per suite, 256 KB per response body, 16 concurrent connections.
- **Token handling:** the test token is read from an environment variable only, never from command-line arguments, and never written to reports.

## Alternatives considered

- **Egress proxy with an allow-list:** strongest isolation, but more infrastructure than the MVP needs; may replace in-process checks later.
- **Run the runner in an isolated network namespace:** good complement; does not remove the need for limits.
- **Allow any URL and trust candidates:** unacceptable for a public service.

## Consequences

- Candidates must deploy on public HTTPS with a valid certificate on port 443.
- **Known limitation: DNS rebinding.** The name is checked, then resolved again by the connection, so a hostile DNS server could return a public address for the check and a private one for the connection. Follow-up: connect to the vetted IP and send Host/SNI separately. Marked `TODO(security)` in code.
- Slow candidate deployments can fail on timeouts; limits are documented for candidates.
