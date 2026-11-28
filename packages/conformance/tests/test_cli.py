from __future__ import annotations

import json
from pathlib import Path

import pytest

from ilk_conformance.cli import main
from ilk_conformance.suite import Expect
from tests.fakeserver import FakeApp, Reply, serve
from tests.helpers import get, one_category_suite, scenario


def write_suite(tmp_path: Path) -> Path:
    suite = one_category_suite(scenario("s1", get("/health", Expect(status=200), uses_token=True)))
    path = tmp_path / "suite.json"
    path.write_text(suite.to_json(), encoding="utf-8")
    return path


def test_cli_runs_and_writes_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    app = FakeApp()
    app.route("GET", "/health", Reply(200, {"status": "ok"}))
    monkeypatch.setenv("MY_TOKEN", "env-token")
    out = tmp_path / "report.json"
    with serve(app) as url:
        code = main(
            [
                "run",
                "--suite",
                str(write_suite(tmp_path)),
                "--base-url",
                url,
                "--token-env",
                "MY_TOKEN",
                "--out",
                str(out),
                "--allow-insecure-localhost",
            ]
        )
    assert code == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["public_view"]["total_score"] == 100.0
    assert "failures" in report["internal_view"]
    assert app.seen[0].headers["X-Test-Token"] == "env-token"
    assert "env-token" not in out.read_text(encoding="utf-8")
    assert "env-token" not in capsys.readouterr().out


def test_cli_requires_token_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MISSING_TOKEN", raising=False)
    code = main(
        [
            "run",
            "--suite",
            str(write_suite(tmp_path)),
            "--base-url",
            "https://example.com",
            "--token-env",
            "MISSING_TOKEN",
            "--out",
            str(tmp_path / "r.json"),
        ]
    )
    assert code == 2


def test_cli_has_no_token_argument() -> None:
    with pytest.raises(SystemExit):
        main(["run", "--token", "x"])


def test_cli_refuses_private_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("T", "x")
    code = main(
        [
            "run",
            "--suite",
            str(write_suite(tmp_path)),
            "--base-url",
            "https://10.0.0.1",
            "--token-env",
            "T",
            "--out",
            str(tmp_path / "r.json"),
        ]
    )
    assert code == 2
    assert not (tmp_path / "r.json").exists()


def test_cli_rejects_bad_suite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("T", "x")
    bad = tmp_path / "bad.json"
    bad.write_text("{}", encoding="utf-8")
    code = main(
        [
            "run",
            "--suite",
            str(bad),
            "--base-url",
            "https://example.com",
            "--token-env",
            "T",
            "--out",
            str(tmp_path / "r.json"),
        ]
    )
    assert code == 2


def test_cli_bad_token_exits_without_echoing_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("T", "SECRET\nX: y")
    code = main(
        [
            "run",
            "--suite",
            str(write_suite(tmp_path)),
            "--base-url",
            "http://127.0.0.1:9",
            "--token-env",
            "T",
            "--out",
            str(tmp_path / "r.json"),
            "--allow-insecure-localhost",
        ]
    )
    assert code == 2
    captured = capsys.readouterr()
    assert "SECRET" not in captured.err + captured.out
