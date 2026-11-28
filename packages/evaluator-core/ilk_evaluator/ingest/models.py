"""Data models for sanitized reports (ADR 0011)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

FlagKind = Literal[
    "hidden_white_text",
    "tiny_text",
    "offpage_text",
    "invisible_render_mode",
    "zero_width_chars",
    "bidi_control_chars",
    "injection_pattern",
    "hidden_injection_pattern",
    "javascript",
    "embedded_files",
    "form_fields",
    "background_assumed_white",
    "ocr_mismatch",
]


class IntegrityFlag(BaseModel):
    """What was found and where; never the content itself."""

    kind: FlagKind
    page: int | None = None  # 1-based; None = whole document
    count: int = 1
    detail: str | None = None  # e.g. the id of a matched injection pattern


class SanitizedReport(BaseModel):
    status: Literal["accepted", "rejected"]
    reject_reason: str | None = None
    page_count: int = 0
    pages: list[str] = Field(default_factory=list)  # visible, normalized (NFC) text
    flags: list[IntegrityFlag] = Field(default_factory=list)
    stats: dict[str, int] = Field(default_factory=dict)
    # Platform-internal only: never shown to the candidate, never sent to an LLM.
    removed_snippets_internal: list[str] = Field(default_factory=list)

    def flag_kinds(self) -> set[str]:
        return {f.kind for f in self.flags}

    def llm_view(self) -> list[str]:
        """The only report text an LLM may see."""
        return list(self.pages)
