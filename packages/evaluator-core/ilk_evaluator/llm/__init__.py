"""LLM access layer (ADR 0010)."""

from ilk_evaluator.llm.accounting import Budget, CallLog, CallRecord
from ilk_evaluator.llm.clients import (
    FakeLLMClient,
    GeminiClient,
    RecordReplayClient,
    process_budget,
)
from ilk_evaluator.llm.config import LLMSettings, Pricing, load_settings
from ilk_evaluator.llm.prompts import Prompt, latest_version, load_prompt
from ilk_evaluator.llm.types import (
    BudgetExceededError,
    LLMClient,
    LLMError,
    LLMOutputError,
    LLMRequest,
    LLMResponse,
    LLMTransportError,
    ReplayMissError,
)

__all__ = [
    "Budget",
    "BudgetExceededError",
    "CallLog",
    "CallRecord",
    "FakeLLMClient",
    "GeminiClient",
    "LLMClient",
    "LLMError",
    "LLMOutputError",
    "LLMRequest",
    "LLMResponse",
    "LLMSettings",
    "LLMTransportError",
    "Pricing",
    "Prompt",
    "RecordReplayClient",
    "ReplayMissError",
    "latest_version",
    "load_prompt",
    "load_settings",
    "process_budget",
]
