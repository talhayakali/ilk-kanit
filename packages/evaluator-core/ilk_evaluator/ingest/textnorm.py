"""Invisible Unicode removal and matching-oriented normalization."""

from __future__ import annotations

import re
import unicodedata

ZERO_WIDTH = frozenset(
    "\u200b\u200c\u200d"  # zero width space / non-joiner / joiner
    "\u2060\u2061\u2062\u2063\u2064"  # word joiner, invisible operators
    "\ufeff"  # zero width no-break space (BOM)
    "\u00ad"  # soft hyphen
    "\u180e"  # Mongolian vowel separator
)
BIDI_CONTROLS = frozenset(
    "\u200e\u200f"  # LRM, RLM
    "\u202a\u202b\u202c\u202d\u202e"  # embeddings / overrides
    "\u2066\u2067\u2068\u2069"  # isolates
    "\u061c"  # Arabic letter mark
)
_TAGS = range(0xE0000, 0xE0080)  # Unicode "tag" characters (invisible ASCII smuggling)


def _is_control(ch: str) -> bool:
    """C0/C1 control characters other than newline and tab (e.g. a NUL left by a
    glyph without a Unicode mapping)."""
    o = ord(ch)
    return (o < 0x20 and o not in (0x09, 0x0A)) or 0x7F <= o <= 0x9F


def strip_invisible(text: str) -> tuple[str, int, int]:
    """Remove zero-width, tag, control and bidi-control characters.

    Returns ``(clean_text, zero_width_removed, bidi_removed)``.
    """
    out: list[str] = []
    zero = bidi = 0
    for ch in text:
        if ch in ZERO_WIDTH or ord(ch) in _TAGS or _is_control(ch):
            zero += 1
        elif ch in BIDI_CONTROLS:
            bidi += 1
        else:
            out.append(ch)
    return "".join(out), zero, bidi


_TR_FOLD = str.maketrans({"ı": "i", "İ": "i", "I": "i"})


def fold_for_matching(text: str) -> str:
    """Case- and accent-insensitive form (Turkish dotted/dotless i folded to ``i``),
    with whitespace collapsed. Used for pattern and quote matching only."""
    text = strip_invisible(text)[0].translate(_TR_FOLD)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold()
    return re.sub(r"\s+", " ", text).strip()
