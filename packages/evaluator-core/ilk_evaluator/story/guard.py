"""Generic guard for LLM-written story text (ADR 0013).

Rules and numbers are rendered by code; the LLM writes only narrative fields. This
guard rejects narrative text that could carry or invent rules:
1. digits (any Unicode numeric character);
2. number words (Turkish and English). Turkish "bir" is also the indefinite article,
   so it is not banned on its own; "bir" + time unit ("bir saat") is;
3. template-supplied forbidden terms (e.g. cancel, limit, hour), with Turkish suffixes;
4. length limits and no markdown headings, links or URLs;
5. a simple language check (mostly Turkish for ``tr``, mostly English for ``en``).

Matching uses ``fold_for_matching`` (case- and accent-insensitive), so all word lists
below are written in folded form.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from ilk_evaluator.ingest.textnorm import fold_for_matching

TR_NUMBER_WORDS = frozenset(
    [
        "sifir",
        "iki",
        "uc",
        "dort",
        "bes",
        "alti",
        "yedi",
        "sekiz",
        "dokuz",
        "on",
        "yirmi",
        "otuz",
        "kirk",
        "elli",
        "altmis",
        "yetmis",
        "seksen",
        "doksan",
        "yuz",
        "bin",
        "milyon",
        "milyar",
        "yarim",
        "ceyrek",
        "duzine",
        "bucuk",
    ]
)
# Suffixes that keep a Turkish number word a number word (ordinal, distributive, case).
TR_NUMBER_SUFFIXES = frozenset(
    [
        "inci",
        "nci",
        "uncu",
        "unci",
        "ncu",
        "er",
        "ar",
        "ser",
        "sar",
        "si",
        "su",
        "sı",
        "li",
        "lu",
        "lik",
        "luk",
        "de",
        "da",
        "den",
        "dan",
        "e",
        "a",
        "i",
        "u",
        "in",
        "un",
        "yi",
        "yu",
        "le",
        "la",
        "ye",
        "ya",
        "ncisi",
        "uncusu",
    ]
)
EN_NUMBER_WORDS = frozenset(
    [
        "zero",
        "two",
        "three",
        "four",
        "five",
        "six",
        "seven",
        "eight",
        "nine",
        "ten",
        "eleven",
        "twelve",
        "thirteen",
        "fourteen",
        "fifteen",
        "sixteen",
        "seventeen",
        "eighteen",
        "nineteen",
        "twenty",
        "thirty",
        "forty",
        "fifty",
        "sixty",
        "seventy",
        "eighty",
        "ninety",
        "hundred",
        "hundreds",
        "thousand",
        "thousands",
        "million",
        "millions",
        "billion",
        "half",
        "halves",
        "quarter",
        "quarters",
        "dozen",
        "dozens",
        "twice",
        "thrice",
    ]
)
# Number words of the other language that are ordinary words in this language.
HOMOGRAPHS: dict[str, frozenset[str]] = {
    "tr": frozenset({"seven"}),  # Turkish "seven" = "who loves"
    "en": frozenset({"on", "bin"}),  # English "on", "bin"
}
TR_TIME_UNITS = "saniye|dakika|saat|gun|hafta|ay|yil"
EN_TIME_UNITS = "second|minute|hour|day|week|month|year|fortnight"
TIME_PHRASES = (
    re.compile(rf"\bbir\s+({TR_TIME_UNITS})\w*"),
    re.compile(rf"\b(one|a|an|single)\s+({EN_TIME_UNITS})s?\b"),
)
# Suffixes allowed after a forbidden term of 3 letters or fewer ("gün" -> "günü", but
# not "güncel" or "güneş"). Longer terms match any continuation ("saat" -> "saatlerce").
SHORT_TERM_SUFFIXES: dict[str, frozenset[str]] = {
    "tr": frozenset(
        "u i e a de da den dan te ta ten tan ler lar lu lik luk un in ne na nde nda".split()
    ),
    "en": frozenset("s es ly ed d".split()),
}

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_MARKDOWN_RE = re.compile(
    r"(^|\n)\s*#|\[[^\]]*\]\([^)]*\)|https?://|www\.|\*\*|__|`|<[a-z/][^>]*>",
    re.IGNORECASE,
)

TR_COMMON = frozenset(
    [
        "ve",
        "bir",
        "bu",
        "icin",
        "ile",
        "da",
        "de",
        "cok",
        "gibi",
        "olan",
        "daha",
        "her",
        "en",
        "ama",
        "veya",
        "ancak",
        "olarak",
        "kadar",
        "bunu",
    ]
)
EN_COMMON = frozenset(
    [
        "the",
        "and",
        "to",
        "of",
        "for",
        "a",
        "an",
        "in",
        "is",
        "with",
        "that",
        "their",
        "our",
        "it",
        "on",
        "are",
        "this",
        "as",
        "by",
        "from",
    ]
)
TR_LETTERS = frozenset("çğıöşüÇĞİÖŞÜ")


@dataclass(frozen=True)
class FieldLimit:
    max_chars: int
    max_words: int | None = None
    single_line: bool = True
    min_chars: int = 1


@dataclass(frozen=True)
class Violation:
    field: str
    # empty, length, digit, number_word, time_phrase, forbidden_term, markdown, language
    rule: str
    detail: str


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(fold_for_matching(text))


def _is_tr_number(token: str) -> bool:
    for word in TR_NUMBER_WORDS:
        if token == word or (token.startswith(word) and token[len(word) :] in TR_NUMBER_SUFFIXES):
            return True
    return False


def _is_number_word(token: str, lang: str) -> bool:
    """This language's number words (Turkish with suffixes), plus the other language's
    as exact words, except its homographs in this language."""
    homographs = HOMOGRAPHS.get(lang, frozenset())
    if lang == "tr":
        return _is_tr_number(token) or (token in EN_NUMBER_WORDS and token not in homographs)
    return token in EN_NUMBER_WORDS or (token in TR_NUMBER_WORDS and token not in homographs)


def _term_hits(token: str, term: str, lang: str) -> bool:
    if token == term:
        return True
    if len(term) >= 4:
        return token.startswith(term)
    suffixes = SHORT_TERM_SUFFIXES.get(lang, frozenset())
    return token.startswith(term) and token[len(term) :] in suffixes


def check_story(
    fields: Mapping[str, str],
    *,
    lang: str,
    limits: Mapping[str, FieldLimit],
    forbidden_terms: Iterable[str] = (),
    language_fields: Iterable[str] = (),
) -> list[Violation]:
    """All violations found; an empty list means the story may be used."""
    violations: list[Violation] = []
    terms = [fold_for_matching(t) for t in forbidden_terms]
    single_terms = [t for t in terms if " " not in t]
    phrase_terms = [t for t in terms if " " in t]
    for name, text in fields.items():
        limit = limits.get(name)
        stripped = text.strip()
        if limit is not None:
            if len(stripped) < limit.min_chars:
                violations.append(Violation(name, "empty", "too short or empty"))
            if len(stripped) > limit.max_chars:
                violations.append(
                    Violation(name, "length", f"{len(stripped)} > {limit.max_chars} chars")
                )
            if limit.max_words is not None and len(stripped.split()) > limit.max_words:
                violations.append(Violation(name, "length", f"more than {limit.max_words} words"))
            if limit.single_line and "\n" in stripped:
                violations.append(Violation(name, "length", "must be a single line"))
        digits = [ch for ch in text if ch.isnumeric()]
        if digits:
            violations.append(Violation(name, "digit", f"{len(digits)} numeric character(s)"))
        if _MARKDOWN_RE.search(text):
            violations.append(Violation(name, "markdown", "markdown, HTML or URL"))
        folded = fold_for_matching(text)
        for token in _words(text):
            if _is_number_word(token, lang):
                violations.append(Violation(name, "number_word", token))
            for term in single_terms:
                if _term_hits(token, term, lang):
                    violations.append(Violation(name, "forbidden_term", term))
        for phrase in phrase_terms:
            if re.search(rf"\b{re.escape(phrase)}", folded):
                violations.append(Violation(name, "forbidden_term", phrase))
        for pattern in TIME_PHRASES:
            m = pattern.search(folded)
            if m:
                violations.append(Violation(name, "time_phrase", m.group(0)))
    lang_text = " ".join(fields.get(f, "") for f in language_fields)
    if lang_text.strip():
        problem = language_problem(lang_text, lang)
        if problem:
            violations.append(Violation(",".join(language_fields), "language", problem))
    return violations


def language_problem(text: str, lang: str) -> str | None:
    """A heuristic check that ``text`` is mostly in ``lang`` (``tr`` or ``en``)."""
    raw_words = re.findall(r"[^\W\d_]+", text, re.UNICODE)
    if len(raw_words) < 8:
        return None  # too short to judge
    folded = [fold_for_matching(w) for w in raw_words]
    tr_score = sum(1 for w in folded if w in TR_COMMON) + sum(
        1 for w in raw_words if any(ch in TR_LETTERS for ch in w)
    )
    en_score = sum(1 for w in folded if w in EN_COMMON)
    share_tr = tr_score / len(raw_words)
    share_en = en_score / len(raw_words)
    if lang == "tr" and not (share_tr >= 0.15 and tr_score > en_score):
        return f"does not look Turkish (tr={share_tr:.2f}, en={share_en:.2f})"
    if lang == "en" and not (share_en >= 0.15 and en_score > tr_score):
        return f"does not look English (en={share_en:.2f}, tr={share_tr:.2f})"
    if lang not in ("tr", "en"):
        return f"unsupported language {lang!r}"
    return None
