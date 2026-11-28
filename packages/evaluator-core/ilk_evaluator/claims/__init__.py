"""Claim verification framework (ADR 0012)."""

from ilk_evaluator.claims.verify import (
    ClaimValue,
    ClaimVerification,
    DroppedClaim,
    ExtractedClaim,
    normalize_for_quote,
    numbers_in,
    quote_on_page,
    times_in,
    verify_claims,
)

__all__ = [
    "ClaimValue",
    "ClaimVerification",
    "DroppedClaim",
    "ExtractedClaim",
    "normalize_for_quote",
    "numbers_in",
    "quote_on_page",
    "times_in",
    "verify_claims",
]
