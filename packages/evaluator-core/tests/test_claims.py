from __future__ import annotations

import pytest
from pydantic import ValidationError

from ilk_evaluator.claims import (
    ExtractedClaim,
    numbers_in,
    quote_on_page,
    times_in,
    verify_claims,
)

PAGES = [
    "Rezervasyon servisi raporu\nSlotlar 45 dakika sürüyor ve çalışma saatleri 09:00–18:00.",
    "Eşzamanlılık için veritabanında   benzersiz kısıt kullandım.\nTEST sayısı: 42.",
]


def claim(quote: str, value: int | bool | str | None = 45, page: int = 1) -> ExtractedClaim:
    return ExtractedClaim(claim_type="slot_minutes", value=value, evidence_quote=quote, page=page)


def test_quote_found_with_whitespace_and_case_tolerance() -> None:
    assert quote_on_page("veritabanında benzersiz KISIT", PAGES[1])
    assert quote_on_page("Slotlar  45\ndakika", PAGES[0])
    assert not quote_on_page("Slotlar 60 dakika", PAGES[0])


def test_quote_normalizes_typographic_quotes_and_dashes() -> None:
    assert quote_on_page("saatleri 09:00-18:00", PAGES[0])  # en dash in page, hyphen in quote


def test_spotlight_marker_is_ignored_in_quotes() -> None:
    marker = "⁘"
    assert quote_on_page(f"benzersiz{marker}kısıt{marker}kullandım", PAGES[1], marker)


def test_hallucinated_and_wrong_page_claims_dropped() -> None:
    claims = [
        claim("Slotlar 45 dakika sürüyor"),
        claim("Slotlar 50 dakika sürüyor"),  # not in the report
        claim("benzersiz kısıt kullandım", value=True, page=1),  # it is on page 2
        claim("Slotlar 45 dakika sürüyor", page=9),  # no such page
    ]
    result = verify_claims(claims, PAGES)
    assert [c.evidence_quote for c in result.kept] == ["Slotlar 45 dakika sürüyor"]
    assert result.hallucinated_claims == 3 and result.contradicted_values == 0


def test_value_contradicting_quote_dropped() -> None:
    def consistent(c: ExtractedClaim) -> bool:
        nums = numbers_in(c.evidence_quote)
        return not nums or c.value in nums

    result = verify_claims(
        [claim("Slotlar 45 dakika sürüyor", value=60), claim("Slotlar 45 dakika", value=45)],
        PAGES,
        value_consistent=consistent,
    )
    assert len(result.kept) == 1 and result.contradicted_values == 1
    assert result.dropped[0].reason == "value_contradicts_quote"


def test_quote_length_limits() -> None:
    with pytest.raises(ValidationError):
        claim("short")
    with pytest.raises(ValidationError):
        claim("x" * 301)


def test_numbers_and_times() -> None:
    text = "Slotlar 45 dakika; saat 9:00, 18.30 ve 21:00; limit 2, 3.5 değil, 2.000 yok"
    assert times_in(text) == ["09:00", "18:30", "21:00"]
    assert 45 in numbers_in(text) and 2 in numbers_in(text)
    assert 9 not in numbers_in(text) and 30 not in numbers_in(text)
