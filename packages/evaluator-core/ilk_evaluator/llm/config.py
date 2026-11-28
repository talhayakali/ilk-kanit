"""LLM configuration: defaults file + environment overrides. No secrets live here."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_DEFAULTS_PATH = Path(__file__).with_name("defaults.toml")


@dataclass(frozen=True)
class Pricing:
    input_per_mtok: float
    output_per_mtok: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input_per_mtok + output_tokens * self.output_per_mtok) / 1e6


@dataclass(frozen=True)
class LLMSettings:
    model: str
    budget_usd: float
    max_output_tokens: int
    log_path: Path
    pricing: dict[str, Pricing]

    def price_for(self, model: str) -> Pricing:
        return self.pricing.get(model, self.pricing["unknown"])


def _load_defaults() -> dict[str, Any]:
    with _DEFAULTS_PATH.open("rb") as f:
        return tomllib.load(f)


def load_settings(env: dict[str, str] | None = None) -> LLMSettings:
    """Defaults from ``defaults.toml``; ``ILK_LLM_MODEL``, ``ILK_LLM_BUDGET_USD`` and
    ``ILK_LLM_LOG`` override them."""
    env = dict(os.environ) if env is None else env
    data = _load_defaults()
    llm = data["llm"]
    pricing = {
        name: Pricing(float(p["input_per_mtok"]), float(p["output_per_mtok"]))
        for name, p in data["pricing"].items()
    }
    return LLMSettings(
        model=env.get("ILK_LLM_MODEL") or str(llm["model"]),
        budget_usd=float(env.get("ILK_LLM_BUDGET_USD") or llm["budget_usd"]),
        max_output_tokens=int(llm["max_output_tokens"]),
        log_path=Path(env.get("ILK_LLM_LOG") or str(llm["log_path"])),
        pricing=pricing,
    )
