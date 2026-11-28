# ADR 0012: Claims need verbatim evidence

- **Status:** Accepted
- **Date:** 2026-11-28

## Context

To compare what a report says with the candidate's parameters and test results, we need the report's claims in structured form ("slot length is 45 minutes", "double bookings are prevented"). LLMs are good at finding such statements but can invent them, paraphrase them into something the report never said, or get a number wrong.

## Decision

- The LLM extracts claims as JSON with a template-defined `claim_type`, a value, the **page**, and an **evidence quote copied verbatim** from the sanitized report (8–300 characters). One call, temperature 0.
- **Code verifies every quote** against the normalized text of that page (whitespace, case, typographic quotes and spotlight markers tolerated). A claim whose quote is not found is **dropped and counted** (`hallucinated_claims`). A claim whose value contradicts its own quote (quote "45 dakika", value 60) is dropped and counted. Malformed values are dropped too.
- **All comparisons are done in code**: parameter claims against the candidate's parameters (`verified`, `mismatch`, `not_reported`; two or more mismatches raise `copy_suspected`), behaviour claims against the conformance report (e.g. "concurrency handled" while the concurrency category failed → `contradicted` and `claim_contradicts_tests`).
- Claim schemas, prompts and comparison rules are template-specific and live in the private repo; the quote-verification framework is public.

## Alternatives considered

- **Trust the extracted values:** cheap, but hallucinations would turn into false accusations or false credit.
- **Ask the LLM to compare claims with parameters:** mixes computation into the LLM (violates ADR 0003) and leaks parameters into prompts.
- **Rule-based extraction only:** brittle across writing styles and two languages.

## Consequences

- Claims stated only in paraphrase across sentences may be missed; this lowers recall, never precision.
- Dropped-claim counts become an eval metric for the extraction prompt (H6).
- Claim check results are inputs to rubric items in H4; they are not scores themselves.
