"""Claims need verbatim evidence (ADR 0012).

An LLM extracts claims from a sanitized report; each claim carries a quote copied from
the report. Code then checks that the quote really occurs on the stated page
(tolerating whitespace and case differences). Claims whose quote is not found are
dropped and counted as hallucinated; claims whose value contradicts their own quote
(e.g. quote says "45 dakika", value is 60) are dropped too.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel, Field

from ilk_evaluator.ingest.textnorm import fold_for_matching

ClaimValue = int | bool | str | None

_QUOTE_CHARS = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "–": "-",
        "—": "-",
        "−": "-",
        " ": " ",
    }
)


class ExtractedClaim(BaseModel):
    claim_type: str  # a template-defined enum value
    value: ClaimValue  # typed by the template (int, bool, "HH:MM", string)
    evidence_quote: str = Field(min_length=8, max_length=300)
    page: int = Field(ge=1)


class DroppedClaim(BaseModel):
    claim: ExtractedClaim
    reason: Literal["quote_not_found", "value_contradicts_quote"]


class ClaimVerification(BaseModel):
    kept: list[ExtractedClaim] = Field(default_factory=list)
    dropped: list[DroppedClaim] = Field(default_factory=list)

    @property
    def hallucinated_claims(self) -> int:
        return sum(1 for d in self.dropped if d.reason == "quote_not_found")

    @property
    def contradicted_values(self) -> int:
        return sum(1 for d in self.dropped if d.reason == "value_contradicts_quote")


def normalize_for_quote(text: str, marker: str | None = None) -> str:
    if marker:
        text = text.replace(marker, " ")
    return fold_for_matching(text.translate(_QUOTE_CHARS))


def quote_on_page(quote: str, page_text: str, marker: str | None = None) -> bool:
    q = normalize_for_quote(quote, marker)
    return bool(q) and q in normalize_for_quote(page_text, marker)


ValueChecker = Callable[[ExtractedClaim], bool]  # False = value contradicts its quote


def verify_claims(
    claims: Sequence[ExtractedClaim],
    pages: Sequence[str],
    *,
    marker: str | None = None,
    value_consistent: ValueChecker | None = None,
) -> ClaimVerification:
    result = ClaimVerification()
    for claim in claims:
        page_ok = 1 <= claim.page <= len(pages)
        if not page_ok or not quote_on_page(claim.evidence_quote, pages[claim.page - 1], marker):
            result.dropped.append(DroppedClaim(claim=claim, reason="quote_not_found"))
            continue
        if value_consistent is not None and not value_consistent(claim):
            result.dropped.append(DroppedClaim(claim=claim, reason="value_contradicts_quote"))
            continue
        result.kept.append(claim)
    return result


# --- helpers for template value checks --------------------------------------------------

_INT_RE = re.compile(r"(?<![\d.,:])\d{1,6}(?![\d:])")
_TIME_RE = re.compile(r"(?<!\d)([01]?\d|2[0-3])[:.]([0-5]\d)(?!\d)")


def numbers_in(text: str) -> list[int]:
    """Standalone integers in ``text`` (times like 09:00 are excluded)."""
    without_times = _TIME_RE.sub(" ", text)
    return [int(m) for m in _INT_RE.findall(without_times)]


def times_in(text: str) -> list[str]:
    """Clock times in ``text``, normalized to ``HH:MM`` ("9:00", "09.00" -> "09:00")."""
    return [f"{int(h):02d}:{m}" for h, m in _TIME_RE.findall(text)]
