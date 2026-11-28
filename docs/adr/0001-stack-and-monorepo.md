# ADR 0001: Stack and monorepo

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

İlk Kanıt needs a candidate-facing web app, a public evidence page for employers, an API, durable storage for submissions, and long-running evaluation jobs (judge calls, defense steps, black-box test runs). Serverless functions on common hosting tiers have hard execution limits (minutes), so long jobs cannot run inside request handlers. Evaluation tooling (PDF parsing, spreadsheet formula checks, simulation) lives in the Python ecosystem. The project is built by one developer who already knows this stack.

## Decision

- **Web:** Next.js + TypeScript + Tailwind.
- **API:** FastAPI (Python).
- **Data:** Supabase (Postgres with row-level security, auth, storage with signed URLs).
- **Jobs:** Redis-backed queue feeding Python evaluation workers; every pipeline step is an idempotent job.
- **LLM:** Gemini API, added later (not before H3) and only for language tasks (see ADR 0003).
- **Repository:** one public monorepo, `ilk-kanit`, with `apps/` (web), `services/` (API, workers), `packages/` (evaluator core, conformance runner), `evals/` (synthetic submission factory and eval reports) and `docs/` (ADRs).

## Alternatives considered

- **Full-stack TypeScript (Next.js API routes only):** loses the Python evaluation ecosystem and hits serverless time limits.
- **Django monolith:** workable, but slower to build the interactive UI and less familiar.
- **Polyrepo (web, API, workers separate):** more release overhead for a single developer; cross-cutting changes span repos.
- **Self-hosted Postgres with custom auth:** more operational work with no product benefit at MVP scale.

## Consequences

- Two languages (TypeScript, Python) and two toolchains in one repo; CI must run both.
- Long work never runs in request handlers; the API only enqueues jobs and reads results.
- Supabase free-tier limits (storage size, project pausing) constrain early retention policies (see ADR 0005).
- Private material is kept out of this repo by design (see ADR 0002).
