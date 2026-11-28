"""LLM access layer (ADR 0010)."""

from ilk_evaluator.llm.accounting import Budget, CallLog, CallRecord
from ilk_evaluator.llm.clients import (
    FakeLLMClient,
    GeminiClient,
    OpenAICompatibleClient,
    RecordReplayClient,
    make_client,
    process_budget,
)
from ilk_evaluator.llm.config import LLMSettings, Pricing, ProviderConfig, load_settings
from ilk_evaluator.llm.prompts import Prompt, latest_version, load_prompt
from ilk_evaluator.llm.ratelimit import RateLimitedError, call_with_rate_limit
from ilk_evaluator.llm.types import (
    BillingRequiredError,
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
    "BillingRequiredError",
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
    "OpenAICompatibleClient",
    "Pricing",
    "Prompt",
    "ProviderConfig",
    "RateLimitedError",
    "RecordReplayClient",
    "ReplayMissError",
    "call_with_rate_limit",
    "latest_version",
    "load_prompt",
    "load_settings",
    "make_client",
    "process_budget",
]
