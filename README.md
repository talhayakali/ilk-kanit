# İlk Kanıt

İlk Kanıt ("First Proof") gives engineering students a personalized, realistic project and turns their report, working prototype and an AI-run oral defense into verifiable evidence for employers.

**Status:** Early development (Phase 0). Evaluator under construction.

## Principles

- **Code computes, AI describes.** Anything with a computable correct answer (parameters, solutions, prototype checks, number checks, the 0–100 score, pass/fail) is done in code. LLMs only handle language, and every LLM output is validated by code. LLMs are never asked for a holistic score. See [ADR 0003](docs/adr/0003-code-computes-ai-describes.md).
- **Private core, open evaluator.** Templates, reference engines, hidden tests and mutants live in a private repository; the evaluator code and eval results are public. See [ADR 0002](docs/adr/0002-private-templates-repo.md).
- **Measure the evaluator before trusting it.** No evaluator version ships without passing a synthetic submission suite. See [ADR 0006](docs/adr/0006-evaluator-gated-by-synthetic-evals.md).

## How AI is used in this project

| Task | Done by |
|---|---|
| Sampling each candidate's personal parameters | Code (seeded sampler) |
| Computing the correct answer / reference behavior | Code (solver or reference engine) |
| Verifying software prototypes | Code (black-box HTTP conformance tests) |
| Checking numbers and claims in the report against results | Code |
| Total score, section minimums, pass/fail | Code |
| Detecting hidden text, invisible characters, copied parameters | Code |
| Writing the project story around code-generated numbers | LLM, validated by code |
| Extracting claims and numbers from a report | LLM, validated by code |
| Scoring narrow qualitative rubric items (yes/no, 0–3) | LLM, sampled 3× and median taken |
| Instantiating defense questions and scoring answers | LLM, flow and timing run by code |

Final review of failing and borderline results stays with a human.

## Repository layout

Planned structure (most directories arrive in later phases):

```
ilk-kanit/
├── apps/web/                 Next.js + TypeScript + Tailwind
├── services/api/             FastAPI
├── packages/evaluator-core/  LLM layer, report ingestion, story guard, claim checks — available
├── packages/conformance/     Black-box HTTP test runner (SSRF-protected) — available
├── evals/                    Synthetic submission factory and eval reports
└── docs/adr/                 Architecture decision records
```

## Architecture decision records

- [0001 Stack and monorepo](docs/adr/0001-stack-and-monorepo.md)
- [0002 Private templates repo](docs/adr/0002-private-templates-repo.md)
- [0003 Code computes, AI describes](docs/adr/0003-code-computes-ai-describes.md)
- [0004 No sandbox in MVP; black-box tests](docs/adr/0004-no-sandbox-in-mvp-black-box-tests.md)
- [0005 No biometrics; video retention](docs/adr/0005-no-biometrics-video-retention.md)
- [0006 Evaluator gated by synthetic evals](docs/adr/0006-evaluator-gated-by-synthetic-evals.md)
- [0007 Public runner, private suites](docs/adr/0007-public-runner-private-suites.md)
- [0008 SSRF and resource limits for black-box testing](docs/adr/0008-ssrf-and-resource-limits.md)
- [0009 No step-level retries; inconclusive runs](docs/adr/0009-no-step-level-retries-inconclusive-runs.md)
- [0010 LLM access layer](docs/adr/0010-llm-access-layer.md)
- [0011 Visible-text-only report ingestion](docs/adr/0011-visible-text-only-report-ingestion.md)
- [0012 Claims need verbatim evidence](docs/adr/0012-claims-need-verbatim-evidence.md)
- [0013 Story generation guardrails](docs/adr/0013-story-generation-guardrails.md)

## CI

Jobs:

- **Docs check:** every ADR must contain the six required sections (Status, Date, Context, Decision, Alternatives considered, Consequences), and every relative link in Markdown files must point to an existing file.
- **Python packages:** `ruff check`, `ruff format --check`, `mypy --strict` and `pytest` for `packages/conformance` and `packages/evaluator-core` on Python 3.12 and 3.13. Tests never call a real LLM in CI (`live` tests are opt-in).

## License

[Apache-2.0](LICENSE)
