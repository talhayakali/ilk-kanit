# ADR 0004: No sandbox in MVP; black-box tests

- **Status:** Accepted
- **Date:** 2026-11-28
- **Amended:** 2026-11-28 (see 0009)

## Context

Software prototypes must be verified by the platform, not just described. Running untrusted candidate code safely requires strong isolation (micro-VMs or gVisor, no egress, no credentials, read-only root, resource limits, hard timeouts). Building or buying that is significant work and cost for an MVP. Software templates such as YZM-01 have a well-defined HTTP contract.

## Decision

- In the MVP, software prototypes are verified by **black-box HTTP conformance tests** run against the candidate's **own deployed API**. The platform never executes candidate code.
- Expected results come from the private reference engine (ADR 0002).
- The HTTP runner must enforce **SSRF protections**:
  - public `https` URLs only;
  - resolve DNS and block private, loopback, link-local, multicast and reserved IP ranges (IPv4 and IPv6), checked for every connection;
  - no redirects followed;
  - per-request timeouts and a total request cap per evaluation;
  - response size limits.
- Sandboxed execution of candidate code is **deferred** to a later phase.

## Alternatives considered

- **Managed sandbox (e2b, Modal) from day one:** safest for execution-based checks, but adds cost, integration time and a vendor dependency before the core is proven.
- **Self-hosted Docker:** plain containers are not adequate isolation for hostile code.
- **Judge0-style runners:** suited to stdin/stdout tasks, not long-running HTTP services.

## Consequences

- Candidates must deploy their API publicly; deployment becomes part of the task.
- Clock control for tests needs a test-only endpoint guarded by a platform-issued token.
- Network flakiness can affect results; the runner retries transport errors only, never assertion failures. *Superseded by ADR 0009 (2026-11-28): the runner performs no step-level retries.*
- Code internals are not inspected directly; the report and the defense cover them.

See also: [ADR 0007](0007-public-runner-private-suites.md), [ADR 0008](0008-ssrf-and-resource-limits.md).
