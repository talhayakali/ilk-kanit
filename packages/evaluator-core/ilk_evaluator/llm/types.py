"""Provider-agnostic LLM interface (ADR 0010).

Every call asks for *structured* output: the response must validate against a pydantic
model (``response_schema``). LLMs are used only for language tasks; they are never
asked for a score (ADR 0003).
"""

from __future__ import annotations

import hashlib
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class LLMError(Exception):
    """Base class for LLM-layer failures callers may want to handle together."""


class LLMOutputError(LLMError):
    """The model's output did not validate against the response schema (after retries)."""


class BudgetExceededError(LLMError):
    """The per-process cost budget or the per-call output token cap would be exceeded."""


class LLMTransportError(LLMError):
    """The provider could not be reached or returned an error."""


class BillingRequiredError(Exception):
    """The provider wants payment (HTTP 402, billing or prepaid-credit errors).

    Deliberately NOT an ``LLMError``: callers that fall back on LLM errors (e.g. story
    generation) must not hide it. Never retried; the run stops and the user is told the
    key is not on the free tier (ADR 0010: this project uses free tiers only).
    """

    def __init__(self, provider: str, detail: str) -> None:
        super().__init__(
            f"{provider}: this key is not on the free tier "
            f"(bu anahtar ücretsiz katmanda değil): {detail[:300]}"
        )
        self.provider = provider


class ReplayMissError(LLMError):
    """Replay mode found no recording for this request."""


class LLMRequest(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True)

    purpose: str  # "story", "claim_extraction", ...
    prompt_id: str  # e.g. "yzm01.story"
    prompt_version: str  # e.g. "1"
    system: str
    user: str
    response_schema: type[BaseModel]
    temperature: float = 0.0
    max_output_tokens: int = Field(default=2048, gt=0)

    def prompt_sha256(self) -> str:
        """Hash of everything that determines the answer (logged instead of the text)."""
        h = hashlib.sha256()
        for part in (
            self.prompt_id,
            self.prompt_version,
            self.system,
            self.user,
            self.response_schema.__name__,
            repr(self.temperature),
            str(self.max_output_tokens),
        ):
            h.update(part.encode("utf-8"))
            h.update(b"\x00")
        return h.hexdigest()

    def user_sha256(self) -> str:
        return hashlib.sha256(self.user.encode("utf-8")).hexdigest()


class LLMResponse(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    parsed: BaseModel
    raw_text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    cost_usd_estimate: float


class LLMClient(Protocol):
    def generate_structured(self, req: LLMRequest) -> LLMResponse: ...
