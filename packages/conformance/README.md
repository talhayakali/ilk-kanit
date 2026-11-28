# ilk-conformance

Template-agnostic black-box HTTP conformance runner for İlk Kanıt. It runs a *suite* (pure JSON data: scenarios, requests, expectations) against a candidate's deployed API and scores it per category. See [ADR 0007](../../docs/adr/0007-public-runner-private-suites.md) and [ADR 0008](../../docs/adr/0008-ssrf-and-resource-limits.md).

The runner is public; suite *contents* are generated per candidate from private templates and are never published.

## Suite format

Schema: [`schema/suite.schema.json`](schema/suite.schema.json). Python model: `ilk_conformance.suite`.

Expectations on a response (all optional, combinable): `status`, `error_code` (the body's `error` field), `json_equals_at` (JSON Pointer → exact value), `json_subset`, `json_length_at` (JSON Pointer → array length), `capture` (variable → JSON Pointer; use later as `{{var}}` in paths, bodies and expected values). Concurrent steps send their requests together and check `expect_group.status_counts`.

Scoring: category score = passed / total scenarios; total = Σ weight × category score (weights sum to 100). A failed scenario in a `critical` category is listed in `critical_failed`.

Reports have two views: `public_view` (for the candidate: category scores only) and `internal_view` (for the platform: failing step, request, expected and actual response, body truncated to 2 KB).

## Safety

- `https://` on port 443 only; `http://` and other ports only with `--allow-insecure-localhost` for `127.0.0.1`/`localhost`.
- Every request resolves the host and refuses private, loopback, link-local, multicast, reserved, unspecified, CGNAT and other non-global addresses (including IPv4-mapped IPv6).
- No redirects. Defaults: 5 s per request, 120 s per suite, 1,000 requests, 256 KB per response, 16 concurrent connections.
- Known limitation: no DNS-rebinding protection yet (ADR 0008).

## Usage

```sh
export ILK_TEST_TOKEN=...   # read from the environment only, never from argv
python -m ilk_conformance run --suite suite.json --base-url https://candidate.example.com \
    --token-env ILK_TEST_TOKEN --out report.json
```

## Development

```sh
uv sync
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run mypy --strict
```
