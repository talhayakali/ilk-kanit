# ADR 0009: No step-level retries; inconclusive runs

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

ADR 0004 said the runner would retry transport errors. Retrying a single request is unsafe for black-box tests: `POST /bookings` is not idempotent, so a retry can create a booking twice and corrupt the double-booking, user-limit and concurrency scenarios. That can unfairly penalize or favor a candidate. Step-level retries also hide real instability in the candidate's server. We still need to be fair when the network, not the candidate, is at fault.

## Decision

- The runner **never retries an individual request**.
- Each scenario ends as `pass`, `fail` (the server answered, but not as expected) or `error` (no usable answer: connection refused or reset, timeout, TLS failure, or not run because a suite budget ran out).
- If errors exceed **5%** of all scenarios (configurable), the run is **`inconclusive`**: no score is given, and the report says `"status": "inconclusive"`.
- Below the threshold, errors count as failures in the score but are listed separately in `internal_view`. `public_view` shows the run status and per-category error counts, nothing more.
- The **caller** (the platform) may run the **whole suite** again, which is safe because every scenario starts with reset + clock. The runner only offers an explicit option, `--max-suite-attempts` (default 1). If the second run is also inconclusive, the result is "prototype could not be verified" and goes to human review.

## Alternatives considered

- **Step-level retries for transport errors:** simplest, but can double non-idempotent requests and mask flakiness.
- **Retry only GET requests:** safer, but still hides instability, and a flaky GET in a scenario that already sent a POST leaves state unclear.
- **Idempotency keys on every request:** would make retries safe, but adds a contract requirement for candidates that is unrelated to the task.

## Consequences

- A candidate's own flakiness shows up as errors and, past the threshold, as an inconclusive run instead of a silently "fixed" score.
- Network problems on our side lead to a re-run or human review, not to a low score.
- The CLI exits with code 3 for inconclusive runs so the platform can route them.
