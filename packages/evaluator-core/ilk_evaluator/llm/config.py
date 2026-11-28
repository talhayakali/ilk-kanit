"""LLM configuration: defaults file + environment overrides. No secrets live here."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

_DEFAULTS_PATH = Path(__file__).with_name("defaults.toml")

Tier = Literal["free", "paid"]
JsonMode = Literal["json_schema", "json_object"]


@dataclass(frozen=True)
class Pricing:
    input_per_mtok: float
    output_per_mtok: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok) / 1e6


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    kind: Literal["gemini", "openai_compatible"]
    api_key_env: str  # "" = no key needed (local Ollama)
    model: str
    base_url: str = ""
    json_mode: JsonMode = "json_schema"
    reasoning_effort: str = ""  # sent only to reasoning models (gpt-oss)


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    model: str
    tier: Tier
    budget_usd: float
    max_calls: int
    max_output_tokens: int
    log_path: Path
    pricing: dict[str, Pricing]
    providers: dict[str, ProviderConfig]

    @property
    def provider_config(self) -> ProviderConfig:
        return self.providers[self.provider]

    def price_for(self, model: str) -> Pricing:
        return self.pricing.get(model, self.pricing["unknown"])

    def cost(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """Estimated USD cost. Always 0 on the free tier (no money is spent)."""
        if self.tier == "free":
            return 0.0
        return self.price_for(model).cost(input_tokens, output_tokens)


def _load_defaults() -> dict[str, Any]:
    with _DEFAULTS_PATH.open("rb") as f:
        return tomllib.load(f)


def load_settings(env: dict[str, str] | None = None) -> LLMSettings:
    env = dict(os.environ) if env is None else env
    data = _load_defaults()
    llm = data["llm"]
    providers = {
        name: ProviderConfig(
            name=name,
            kind=p["kind"],
            api_key_env=str(p.get("api_key_env", "")),
            model=str(p.get("model", "")),
            base_url=str(p.get("base_url", "")),
            json_mode=p.get("json_mode", "json_schema"),
            reasoning_effort=str(p.get("reasoning_effort", "")),
        )
        for name, p in data["providers"].items()
    }
    provider = env.get("ILK_LLM_PROVIDER") or str(llm["provider"])
    if provider not in providers:
        raise ValueError(f"unknown ILK_LLM_PROVIDER {provider!r}; known: {sorted(providers)}")
    model = env.get("ILK_LLM_MODEL") or providers[provider].model
    if not model:
        raise ValueError(f"provider {provider!r} needs ILK_LLM_MODEL")
    tier = env.get("ILK_LLM_TIER") or str(llm["tier"])
    if tier not in ("free", "paid"):
        raise ValueError(f"ILK_LLM_TIER must be 'free' or 'paid', got {tier!r}")
    pricing = {
        name: Pricing(float(p["input_per_mtok"]), float(p["output_per_mtok"]))
        for name, p in data["pricing"].items()
    }
    return LLMSettings(
        provider=provider,
        model=model,
        tier=tier,  # type: ignore[arg-type]
        budget_usd=float(env.get("ILK_LLM_BUDGET_USD") or llm["budget_usd"]),
        max_calls=int(env.get("ILK_LLM_MAX_CALLS") or llm["max_calls"]),
        max_output_tokens=int(llm["max_output_tokens"]),
        log_path=Path(env.get("ILK_LLM_LOG") or str(llm["log_path"])),
        pricing=pricing,
        providers=providers,
    )
