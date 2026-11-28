# CLAUDE.md

İlk Kanıt gives engineering students a personalized, realistic project and turns their report, working prototype and an AI-run oral defense into verifiable evidence for employers. Core rule (ADR 0003): anything with a computable correct answer is done in code; LLMs are used only for language tasks, every LLM output is validated by code, and the 0–100 score is always computed by code.

## Privacy boundary

- This repository is (or will be) **public**.
- Templates, reference engines, solvers, hidden tests and mutants live in the private `ilk-kanit-templates` repo. **Never copy anything from it into this repo**, into client bundles, or into LLM prompts.

## Commands

- No code yet. CI (`.github/workflows/ci.yml`) checks ADR sections and relative Markdown links.
- When Python packages arrive: `uv run ruff check .`, `uv run mypy --strict`, `uv run pytest -q`.

## Conventions

- Code, comments, README and ADRs in English.
- Conventional Commits (`feat:`, `fix:`, `test:`, `docs:`, `chore:`).
- New architecture decisions go in `docs/adr/NNNN-title.md` with Status, Date, Context, Decision, Alternatives considered, Consequences.

**Do not push or create remote repositories without explicit user approval.**
