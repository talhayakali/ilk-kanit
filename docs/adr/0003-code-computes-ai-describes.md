# ADR 0003: Code computes, AI describes

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

LLM judges are inconsistent across runs on the same input, tend to be lenient, and are vulnerable to instructions hidden inside the text they grade. Letting an LLM choose randomness also fails: it repeats the same "random" choices. Code is deterministic, reproducible and cannot be talked into a higher score. The product's credibility with employers depends on scores being reproducible and explainable.

## Decision

- Anything with a computable correct answer is done **in code**: parameter sampling, solving, prototype verification, number checks, detection of copied parameters, the total score and the pass/fail decision.
- LLMs are used **only for language tasks**: writing story text around code-generated numbers, extracting claims and numbers from reports, scoring narrow qualitative rubric items (yes/no or 0–3), and generating defense questions from templates.
- **Every LLM output is validated by code** (schema, allowed values, numbers cross-checked against parameters and test results). Outputs that fail validation are rejected.
- The **0–100 score is always computed by code** from rubric items. LLMs are never asked for a holistic score.
- Narrow LLM-scored items are sampled several times and the median is used.

## Alternatives considered

- **LLM-as-judge for the whole submission:** simplest, but unstable, unexplainable and injectable.
- **Human grading only:** accurate, but does not scale and is slow for candidates.
- **No LLMs at all:** cannot assess written reasoning or run an oral defense.

## Consequences

- Each template needs real engineering work: a sampler, a solver or reference engine, and hidden tests.
- LLM prompts are small and single-purpose, which makes them testable (see ADR 0006).
- Some qualitative judgment remains subjective; human review stays in the loop for failing and borderline results.
