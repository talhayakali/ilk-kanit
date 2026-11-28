# ADR 0002: Private templates repo

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Each project template has a public face (title, level, deliverables) and a secret core: the parameter space, the seeded sampler, the solver or reference engine that defines the correct answer, the hidden conformance tests, and the mutants used to validate the evaluator. If the secret core leaks, candidates can reverse-engineer expected answers, overfit to hidden tests, or reuse another person's parameters. The main repo is meant to be open source.

## Decision

- Templates, solvers, reference engines, hidden tests and mutants live in a separate **private** repository, `ilk-kanit-templates`.
- Nothing from that repo is copied into `ilk-kanit`, sent to clients (browser bundles, or API responses beyond the candidate's own assignment text), or placed in any LLM context.
- The evaluation worker image is built in CI from the private repo; only the worker runtime has access to it.
- Eval *results* (aggregate metrics, reports) may be published in the public repo.

## Alternatives considered

- **Everything public, relying on per-candidate parameters:** parameters stop copying of numbers but not of hidden test logic; candidates could run the hidden suite locally.
- **Private submodule inside the public repo:** easy to leak through misconfigured CI or forks; the boundary is less obvious to contributors.
- **Closed-source monorepo:** gives up the trust and career value of open evaluator code.

## Consequences

- Two repos to version and keep compatible; the worker pins a template version.
- Contributors to the public repo cannot run hidden tests; public CI uses only public fixtures.
- Any tooling that builds LLM prompts must take its inputs from an allow-listed set of public fields.
