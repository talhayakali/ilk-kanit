# ADR 0010: LLM access layer

- **Status:** Accepted
- **Date:** 2026-11-28
- **Amended:** 2026-11-28 (free tiers only; OpenAI-compatible providers; 429 handling)

## Context

From H3 on, LLMs write story text and extract claims from reports (ADR 0003). We need provider independence, outputs that code can validate, tests that are deterministic and free, a record of what every call cost and which prompt produced it, and protection against runaway spending. Candidate data is personal data; provider terms differ between free and paid tiers.

## Decision

- A provider-agnostic `LLMClient` protocol with one method, `generate_structured(LLMRequest) -> LLMResponse`. Every request names a pydantic response schema; output is always re-validated by pydantic. Invalid output is re-requested at most twice, then `LLMOutputError`.
- **Gemini first** (`GeminiClient`, `google-genai`, JSON-schema structured output). The model id is not hard-coded: it comes from `ILK_LLM_MODEL`, defaulting to a cheap Flash-Lite class model set in a config file with its prices.
- **Deterministic tests:** `FakeLLMClient` (answers keyed by prompt id, version and user-text hash) and `RecordReplayClient` (records real answers to JSON, replays them without network). Tests never reach the network by default; real-API tests are marked `live` and run only with `-m live` and a key.
- **Versioned prompts** in files (`prompts/<id>/v<N>.md`); a change creates a new version, old versions stay.
- **Metadata-only call log** (`var/llm_calls.jsonl`): time, purpose, prompt id/version, prompt hash, model, tokens, latency, estimated cost. Prompt and response text are never logged.
- **Budget guard:** a per-process cost cap (`ILK_LLM_BUDGET_USD`, default 1.00) and a per-call output-token cap.
- The API key is read only from `GEMINI_API_KEY`; `.env` is git-ignored.
- **Real candidate data only on a paid API tier** (free-tier inputs may be used to improve the provider's products). H3 uses synthetic data only.

## Alternatives considered

- **Call the SDK directly where needed:** fastest to write, but untestable without the network and tied to one provider.
- **A general LLM framework (LangChain etc.):** more moving parts than three narrow, schema-bound tasks need.
- **Free-text output parsed with regexes:** fragile; structured output plus validation is stricter.

## Consequences

- Swapping or adding a provider (e.g. a second model family for synthetic reports in H4) means one new client class.
- Recorded fixtures must contain synthetic data only, since they include raw model text.
- Cost and prompt-version history is available for evals (ADR 0006) without storing content.

## Amendment (2026-11-28): free tiers only

- The project uses **no paid API**. Development and synthetic data run on the **Gemini free tier** and the **Groq free plan**. On the free tier (`ILK_LLM_TIER=free`, the default) every cost estimate is recorded as 0; the budget guard stays active through a per-process call cap (`ILK_LLM_MAX_CALLS`).
- An `OpenAICompatibleClient` serves Groq, OpenRouter and Ollama; provider and model come from `ILK_LLM_PROVIDER` / `ILK_LLM_MODEL`. **Groq is the second model family** (non-Google models), e.g. for synthetic reports in H4.
- LLM calls answered with HTTP 429 are retried at most 3 times, honouring `Retry-After`; waits over two minutes are not waited out. This applies to LLM providers only; requests to candidates' servers are never retried (ADR 0009).
- **Real candidate data is never sent to the free Gemini tier.** Before any real data is processed, the chosen provider's terms on training with inputs must be checked and recorded in a new ADR.
