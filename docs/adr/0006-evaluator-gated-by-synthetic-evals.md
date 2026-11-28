# ADR 0006: Evaluator gated by synthetic evals

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

The evaluator (code, prompts, rubric and model choice) decides outcomes that people show to employers. Volunteers for human calibration are hard to find early. We can, however, generate synthetic submissions whose correct outcome is known in advance: the correct reference implementation, deliberately broken mutants, and synthetic reports and defenses with known flaws.

## Decision

No evaluator version (model, prompt, rubric) ships unless it passes the synthetic submission suite:

- the correct reference scores **100**;
- **all mutants are caught**, each in its own category;
- true positive rate and true negative rate on pass/fail are each **≥ 90%**;
- the run-to-run spread of the total score on the same submission is **≤ 5 points**.

This is enforced as a **CI gate from H6 on**. Every change to a model, prompt or rubric re-runs the suite.

## Alternatives considered

- **Ship and monitor in production:** real candidates would absorb the errors.
- **Human-graded calibration set first:** better ground truth, but blocked on volunteers; it is planned as a second calibration round during the pilot.
- **Manual spot checks:** not reproducible and do not scale with prompt iterations.

## Consequences

- Synthetic submissions prove technical correctness, not employer trust or how real students write; those are validated separately.
- Eval runs cost money; the suite must stay small and use cheap models during development.
- Eval reports become public artifacts in `evals/`.
