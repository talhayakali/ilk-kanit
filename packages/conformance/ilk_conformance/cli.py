"""Command line: ``python -m ilk_conformance run --suite ... --base-url ... --token-env ...``.

The test token is read only from an environment variable, never from argv, so it
does not end up in shell history or process listings.

Exit codes: 0 run completed (any score), 2 usage or target error, 3 inconclusive
(too many transport errors; the platform sends the result to human review).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from ilk_conformance.runner import DEFAULT_MAX_ERROR_RATE, run_suite
from ilk_conformance.safety import TargetRefused
from ilk_conformance.suite import Suite, SuiteError

EXIT_INCONCLUSIVE = 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ilk_conformance")
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="run a suite against a deployed API")
    run.add_argument("--suite", required=True, type=Path, help="suite JSON file")
    run.add_argument("--base-url", required=True, help="https://... base URL of the API")
    run.add_argument(
        "--token-env",
        required=True,
        help="name of the environment variable holding the test token",
    )
    run.add_argument("--out", required=True, type=Path, help="where to write the report JSON")
    run.add_argument(
        "--max-suite-attempts",
        type=int,
        default=1,
        help="run the whole suite again (up to N attempts) if a run is inconclusive",
    )
    run.add_argument(
        "--max-error-rate",
        type=float,
        default=DEFAULT_MAX_ERROR_RATE,
        help="share of scenarios with transport errors above which a run is inconclusive",
    )
    run.add_argument(
        "--allow-insecure-localhost",
        action="store_true",
        help="allow http:// and any port for 127.0.0.1/localhost (local testing only)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    token = os.environ.get(args.token_env)
    if not token:
        print(f"error: environment variable {args.token_env} is not set", file=sys.stderr)
        return 2
    try:
        suite = Suite.from_json(args.suite.read_text(encoding="utf-8"))
    except (OSError, SuiteError) as exc:
        print(f"error: cannot load suite: {exc}", file=sys.stderr)
        return 2
    try:
        report = run_suite(
            suite,
            args.base_url,
            token=token,
            allow_insecure_localhost=args.allow_insecure_localhost,
            max_suite_attempts=args.max_suite_attempts,
            max_error_rate=args.max_error_rate,
        )
    except TargetRefused as exc:
        print(f"error: target refused: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:  # e.g. malformed token; the message never contains it
        print(f"error: {exc}", file=sys.stderr)
        return 2
    out = {"public_view": report.public_view(), "internal_view": report.internal_view()}
    args.out.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report.public_view(), indent=2, ensure_ascii=False))
    return 0 if report.status == "completed" else EXIT_INCONCLUSIVE
