from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel

from ilk_evaluator.llm import (
    Budget,
    BudgetExceededError,
    CallLog,
    FakeLLMClient,
    GeminiClient,
    LLMOutputError,
    LLMRequest,
    LLMTransportError,
    RecordReplayClient,
    ReplayMissError,
    load_prompt,
    load_settings,
)
from ilk_evaluator.llm.prompts import latest_version


class Answer(BaseModel):
    word: str
    n: int


SECRET_TEXT = "candidate-secret-sentence-xyz"


def request(user: str = "hello", **kw: Any) -> LLMRequest:
    return LLMRequest(
        purpose="test",
        prompt_id="t.echo",
        prompt_version="1",
        system="system text",
        user=user,
        response_schema=Answer,
        **kw,
    )


# --- settings ---------------------------------------------------------------------------


def test_settings_defaults_and_env_override(tmp_path: Path) -> None:
    s = load_settings({})
    assert s.model == "gemini-3.1-flash-lite"
    assert s.budget_usd == 1.0
    assert s.price_for("gemini-3.1-flash-lite").cost(1_000_000, 1_000_000) == pytest.approx(1.75)
    assert s.price_for("some-new-model").output_per_mtok >= 12.0  # conservative
    s2 = load_settings(
        {"ILK_LLM_MODEL": "m", "ILK_LLM_BUDGET_USD": "0.2", "ILK_LLM_LOG": str(tmp_path / "x")}
    )
    assert (s2.model, s2.budget_usd, s2.log_path) == ("m", 0.2, tmp_path / "x")


# --- fake -------------------------------------------------------------------------------


def test_fake_keyed_by_prompt_and_user_hash() -> None:
    req = request("a")
    fake = FakeLLMClient()
    fake.add(req, Answer(word="x", n=1))
    assert fake.generate_structured(req).parsed == Answer(word="x", n=1)
    with pytest.raises(KeyError):
        fake.generate_structured(request("b"))
    with pytest.raises(KeyError):
        fake.generate_structured(request("a").model_copy(update={"prompt_version": "2"}))


def test_fake_sequence_and_schema_validation() -> None:
    req = request()
    fake = FakeLLMClient({FakeLLMClient.key(req): [{"word": "a", "n": 1}, {"word": "b", "n": 2}]})
    assert [fake.generate_structured(req).parsed for _ in range(3)] == [
        Answer(word="a", n=1),
        Answer(word="b", n=2),
        Answer(word="b", n=2),
    ]
    bad = FakeLLMClient({FakeLLMClient.key(req): '{"word": 1}'})
    with pytest.raises(LLMOutputError):
        bad.generate_structured(req)


# --- record / replay --------------------------------------------------------------------


def test_record_then_replay_without_inner(tmp_path: Path) -> None:
    req = request()
    inner = FakeLLMClient(
        {FakeLLMClient.key(req): [{"word": "first", "n": 1}, {"word": "second", "n": 2}]}
    )
    rec = RecordReplayClient(tmp_path, "record", inner)
    got = [rec.generate_structured(req).parsed for _ in range(2)]
    files = sorted((tmp_path / "t.echo" / "v1").glob("*.json"))
    assert len(files) == 2
    replay = RecordReplayClient(tmp_path, "replay")
    assert [replay.generate_structured(req).parsed for _ in range(2)] == got
    with pytest.raises(ReplayMissError):
        replay.generate_structured(req)  # a third identical call was never recorded
    with pytest.raises(ReplayMissError):
        RecordReplayClient(tmp_path, "replay").generate_structured(request("other"))


def test_record_mode_needs_inner(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        RecordReplayClient(tmp_path, "record")


def test_replay_rejects_path_traversal(tmp_path: Path) -> None:
    req = request().model_copy(update={"prompt_id": "../escape"})
    with pytest.raises(ValueError):
        RecordReplayClient(tmp_path, "replay").generate_structured(req)


# --- gemini (SDK call injected; no network) -----------------------------------------------


def fake_result(text: str, prompt_tokens: int = 1000, out_tokens: int = 200) -> Any:
    usage = SimpleNamespace(
        prompt_token_count=prompt_tokens, candidates_token_count=out_tokens, thoughts_token_count=0
    )
    return SimpleNamespace(text=text, usage_metadata=usage)


class ScriptedGenerate:
    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kw: Any) -> Any:
        self.calls.append(kw)
        return fake_result(self.texts[min(len(self.calls) - 1, len(self.texts) - 1)])


def gemini(
    tmp_path: Path, gen: ScriptedGenerate, budget: float = 1.0, tier: str = "paid"
) -> GeminiClient:
    settings = load_settings({"ILK_LLM_LOG": str(tmp_path / "calls.jsonl"), "ILK_LLM_TIER": tier})
    return GeminiClient(
        settings=settings,
        budget=Budget(budget),
        log=CallLog(settings.log_path),
        generate=gen,
    )


def test_gemini_structured_output_cost_and_log(tmp_path: Path) -> None:
    gen = ScriptedGenerate('{"word": "ok", "n": 3}')
    client = gemini(tmp_path, gen)
    resp = client.generate_structured(request(SECRET_TEXT))
    assert resp.parsed == Answer(word="ok", n=3)
    assert (resp.input_tokens, resp.output_tokens) == (1000, 200)
    assert resp.cost_usd_estimate == pytest.approx((1000 * 0.25 + 200 * 1.5) / 1e6)
    config = gen.calls[0]["config"]
    assert config.response_mime_type == "application/json"
    assert config.response_json_schema["properties"].keys() == {"word", "n"}
    assert gen.calls[0]["model"] == "gemini-3.1-flash-lite"
    lines = (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    assert {"time", "purpose", "prompt_id", "prompt_version", "prompt_sha256", "model"} <= set(
        record
    )
    assert record["input_tokens"] == 1000 and record["ok"] is True
    log_text = (tmp_path / "calls.jsonl").read_text(encoding="utf-8")
    assert SECRET_TEXT not in log_text and "system text" not in log_text and "ok" in log_text


def test_gemini_retries_invalid_output_twice_then_succeeds(tmp_path: Path) -> None:
    gen = ScriptedGenerate("not json", '{"word": 5}', '{"word": "w", "n": 1}')
    assert gemini(tmp_path, gen).generate_structured(request()).parsed == Answer(word="w", n=1)
    assert len(gen.calls) == 3


def test_gemini_gives_up_after_three_invalid_outputs(tmp_path: Path) -> None:
    gen = ScriptedGenerate("nope")
    with pytest.raises(LLMOutputError):
        gemini(tmp_path, gen).generate_structured(request())
    assert len(gen.calls) == 3
    records = [json.loads(x) for x in (tmp_path / "calls.jsonl").read_text().splitlines()]
    assert [r["ok"] for r in records] == [False, False, False]


def test_budget_guard_stops_calls(tmp_path: Path) -> None:
    gen = ScriptedGenerate('{"word": "ok", "n": 1}')
    client = gemini(tmp_path, gen, budget=0.0005)  # one call costs 0.00055
    client.generate_structured(request())
    with pytest.raises(BudgetExceededError):
        client.generate_structured(request())
    assert len(gen.calls) == 1


def test_output_token_cap(tmp_path: Path) -> None:
    gen = ScriptedGenerate('{"word": "ok", "n": 1}')
    with pytest.raises(BudgetExceededError):
        gemini(tmp_path, gen).generate_structured(request(max_output_tokens=100_000))
    assert gen.calls == []


def test_sdk_errors_become_transport_errors(tmp_path: Path) -> None:
    def boom(**kw: Any) -> Any:
        raise RuntimeError("503")

    settings = load_settings({"ILK_LLM_LOG": str(tmp_path / "c.jsonl")})
    client = GeminiClient(settings=settings, budget=Budget(1), generate=boom)
    with pytest.raises(LLMTransportError):
        client.generate_structured(request())


def test_missing_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(LLMTransportError, match="GEMINI_API_KEY"):
        GeminiClient(budget=Budget(1))


# --- prompts ------------------------------------------------------------------------------


def test_prompt_files(tmp_path: Path) -> None:
    d = tmp_path / "x.story"
    d.mkdir()
    (d / "v1.md").write_text("# system\nBe brief.\n\n# user\nTopic: {topic} {{literal}}\n", "utf-8")
    (d / "v2.md").write_text("# system\nS2\n# user\nU2 {topic}\n", "utf-8")
    p = load_prompt(tmp_path, "x.story", "1")
    assert p.system == "Be brief."
    assert p.render_user(topic="sports") == "Topic: sports {literal}"
    assert latest_version(tmp_path, "x.story") == "2"
    (d / "v3.md").write_text("no sections", "utf-8")
    with pytest.raises(ValueError):
        load_prompt(tmp_path, "x.story", "3")
    with pytest.raises(ValueError):
        load_prompt(tmp_path, "../x", "1")


# --- live -------------------------------------------------------------------------------


@pytest.mark.live
def test_live_gemini_structured_smoke() -> None:
    if not os.environ.get("GEMINI_API_KEY"):
        pytest.skip("GEMINI_API_KEY not set")
    resp = GeminiClient().generate_structured(
        request("Return the word 'merhaba' and the number 7.", max_output_tokens=200)
    )
    assert isinstance(resp.parsed, Answer)
    assert resp.input_tokens > 0


def test_gemini_keeps_its_sdk_client_alive(monkeypatch: pytest.MonkeyPatch) -> None:
    """The SDK client closes its HTTP session when garbage-collected, so GeminiClient must
    hold a reference to it (found in the live smoke run)."""
    import gc
    import weakref

    from google import genai

    created: list[weakref.ref[Any]] = []

    class DummySdk:
        def __init__(self, api_key: str) -> None:
            self.models = SimpleNamespace(generate_content=lambda **kw: None)
            created.append(weakref.ref(self))

    monkeypatch.setattr(genai, "Client", DummySdk)
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    client = GeminiClient(budget=Budget(1))
    gc.collect()
    assert created[0]() is not None
    del client
