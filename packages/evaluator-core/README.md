# ilk-evaluator-core

Public evaluator building blocks for İlk Kanıt. Template-specific prompts, schemas and rules live in the private templates repo (ADR 0002).

| Module | What it does | ADR |
|---|---|---|
| `ilk_evaluator.llm` | Provider-agnostic `LLMClient`; Gemini, OpenAI-compatible (Groq, OpenRouter, Ollama), Fake and record/replay clients; 429 handling; versioned prompt files; metadata-only call log; budget guard | [0010](../../docs/adr/0010-llm-access-layer.md) |
| `ilk_evaluator.ingest` | Visible-text-only PDF ingestion, hidden-content and injection flags, spotlighting, optional OCR cross-check | [0011](../../docs/adr/0011-visible-text-only-report-ingestion.md) |
| `ilk_evaluator.claims` | Verbatim-quote verification of LLM-extracted claims | [0012](../../docs/adr/0012-claims-need-verbatim-evidence.md) |
| `ilk_evaluator.story` | Guard for LLM-written narrative text (no digits, number words, rule terms) | [0013](../../docs/adr/0013-story-generation-guardrails.md) |

## Configuration (environment only)

| Variable | Meaning |
|---|---|
| `ILK_LLM_PROVIDER` | `gemini` (default), `groq`, `openrouter` or `ollama` |
| `ILK_LLM_MODEL` | Model id; provider defaults in `ilk_evaluator/llm/defaults.toml` (Gemini: a Flash-Lite model; Groq: `openai/gpt-oss-20b`); required for OpenRouter (`...:free` models) and Ollama |
| `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY` | Provider keys. Never put them in a file or a commit. Ollama needs none. |
| `ILK_LLM_TIER` | `free` (default; every cost estimate is 0) or `paid` |
| `ILK_LLM_MAX_CALLS` | Per-process call cap (default 300); the budget guard on the free tier |
| `ILK_LLM_BUDGET_USD` | Per-process cost cap (default 1.00; bites on the paid tier) |
| `ILK_LLM_LOG` | Call log path (default `var/llm_calls.jsonl`, git-ignored; metadata only) |
| `ILK_OCR_CHECK` | `1` enables the OCR cross-check |

LLM calls answered with HTTP 429 are retried at most 3 times, honouring `Retry-After` (also Groq's `x-ratelimit-reset-*`, OpenRouter's `X-RateLimit-Reset` and Gemini's `retryDelay`). This never applies to candidates' servers (ADR 0009).

The project runs on free tiers only. Real candidate data is never sent to the free Gemini tier (ADR 0010).

## Dependencies and licenses

| Package | License | Use |
|---|---|---|
| `pydantic` (v2) | MIT | Schemas and validation of LLM output |
| `google-genai` | Apache-2.0 | Gemini client |
| `pdfplumber` (on `pdfminer.six`) | MIT | Character-level PDF reading |
| `reportlab` (dev) | BSD | Generating fixture PDFs in tests |
| `pypdfium2` (optional `ocr` extra, dev) | Apache-2.0 / BSD | Rendering pages for OCR |
| `tesseract` (system, optional) | Apache-2.0 | OCR (`tur+eng`) |

PyMuPDF/`fitz` is deliberately not used (AGPL).

## Known limits

- The white-text rule assumes a white page; text on a dark filled rectangle stays visible, text on dark *images* is still treated as hidden and flagged with `background_assumed_white` for review.
- Text render mode is read with a small pdfminer device subclass (modes 3 and 7 count as invisible).
- OCR is optional and skipped when `tesseract` with Turkish data is not installed.

## Development

```sh
uv sync
uv run pytest -q                  # no network; live tests are excluded
uv run pytest -q -m live          # real API, needs GEMINI_API_KEY
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict
```
