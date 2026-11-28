# ADR 0007: Public runner, private suites

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Software prototypes are verified with black-box HTTP tests (ADR 0004). Two different things are involved: the *machinery* that sends requests, checks responses and scores categories, and the *content* (scenarios and expected values) that encodes each template's correct behavior. Publishing the content would let candidates overfit to the hidden tests; hiding the machinery would make results harder to trust and audit.

## Decision

- The conformance runner (`packages/conformance`, package `ilk_conformance`), the suite JSON format and its JSON Schema are **public** and **template-agnostic**. They know nothing about bookings or any other template.
- Suite **contents** are generated per candidate (parameters + seed) from the private templates repo (ADR 0002), with expected values computed by the template's reference engine. Suites are never published or sent to candidates.
- Candidates see only the report's `public_view`: total score and passed/total per category, plus critical-category failures. No scenario, step, path, body or expected value appears in it. The `internal_view` with failure details stays on the platform.
- Dependency direction is one-way: the private repo installs the public runner; the public repo never imports the private one.

## Alternatives considered

- **Runner inside the private repo:** simpler packaging, but loses auditability and the open-source value of the evaluator.
- **Publish suites too:** fully transparent, but candidates could test against the exact hidden scenarios.
- **Show failing scenarios to candidates:** more helpful feedback, but leaks the hidden tests one failure at a time.

## Consequences

- The suite format is a public contract; changes need a `suite_version` bump.
- Feedback to candidates is coarse (category level). Category names and the API contract must be descriptive enough to act on.
- The runner's correctness can be tested publicly with fake servers; template-specific correctness is proven privately (the reference scores 100, mutants are caught).
