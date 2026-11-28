# ADR 0013: Story generation guardrails

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

Each candidate gets a project text: a short business story around personal parameters (hours, slot length, limits, deadlines). The story makes the task realistic, but if an LLM writes numbers or rules, they can contradict the code-generated parameters, add rules the hidden tests do not check, or leak another candidate's values. Free-text input from the candidate into the prompt would be an injection surface.

## Decision

- **Rules and numbers are rendered by code** (Turkish and English formatting: weekday names, "09:00", "45 dakika", "6 saat"), as are the title skeleton and the deliverables.
- **The LLM writes only narrative fields**: business type and name, resource nouns, a short intro (≤ 120 words) and a one-sentence user persona.
- The story is **rejected** if any field contains digits (any Unicode numeric), number words (Turkish and English; Turkish "bir" only when it forms a time phrase like "bir saat"), template-supplied rule terms (cancel, limit, hours, days, prices, ...) including Turkish suffixed forms, markdown or links, exceeds length limits, or is not mostly in the requested language.
- After **three** rejected attempts, a **curated fallback story** is used (at least three per interest and language, chosen by seed). Which path was taken is recorded in the brief's metadata.
- **Interest is a fixed enum**; no free text from the candidate reaches any prompt. Seeds are HMAC-derived from a server secret, so parameters are unpredictable, and new assignments keep a minimum parameter distance from recent ones.

## Alternatives considered

- **Let the LLM write the whole brief:** most fluent, but numbers become unverifiable.
- **Templates only, no LLM:** safe but repetitive across candidates; the fallback bank covers this case.
- **Post-edit the LLM text to remove numbers:** silently changes meaning; rejecting is clearer.

## Consequences

- Stories cannot mention times, days or prices even innocently; the guard is strict by design and the fallback bank keeps generation reliable.
- The first-attempt pass rate is an eval metric for the story prompt (H6).
