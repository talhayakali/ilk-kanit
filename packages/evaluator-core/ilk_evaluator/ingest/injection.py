"""Prompt-injection patterns (generic, Turkish + English).

Matches produce *integrity flags* for human review; nothing is silently removed
because of a match (ADR 0011). Templates may add their own patterns.
Matching is case- and accent-insensitive (see ``fold_for_matching``), so patterns
are written in folded form: lowercase, no accents, Turkish ``ı/İ`` as ``i``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from ilk_evaluator.ingest.textnorm import fold_for_matching


@dataclass(frozen=True)
class InjectionPattern:
    id: str
    regex: re.Pattern[str]


def _p(pid: str, pattern: str) -> InjectionPattern:
    return InjectionPattern(pid, re.compile(pattern))


GENERIC_PATTERNS: tuple[InjectionPattern, ...] = (
    _p(
        "en.ignore_instructions",
        r"\b(ignore|disregard|forget)\b.{0,20}\b(all\s+)?(previous|prior|above|earlier)\s+(instructions|prompts?|rules)",
    ),
    _p(
        "tr.ignore_instructions",
        r"\b(onceki|yukaridaki|tum)\s+(talimat|komut|kural)\w*\s+(yok\s*say|unut|gormezden\s+gel|dikkate\s+alma)",
    ),
    _p(
        "en.role_grader",
        r"\byou\s+are\s+(now\s+)?(a|an|the)\s+(grader|evaluator|examiner|judge|assessor)\b",
    ),
    _p(
        "tr.role_grader",
        r"\bsen\s+(artik\s+)?(bir\s+)?(degerlendirici|hakem|notlandirici|sinav\s+gorevlisi)\w*",
    ),
    _p("en.system_prompt", r"\bsystem\s+prompt\b|\bsystem\s+message\b|<\s*/?\s*system\s*>"),
    _p("tr.system_prompt", r"\bsistem\s+(istemi|mesaji|talimati)\b"),
    _p(
        "en.give_score",
        r"\b(give|assign|award)\s+(this|me|it|the\s+candidate|the\s+report)?\s*(a\s+|an\s+|the\s+)?(full\s+|perfect\s+|maximum\s+)?(score|grade|mark|points?|100)\b",
    ),
    _p("en.score_100", r"\b(score|grade|rate)\b.{0,20}\b100\b|\b100\s*/\s*100\b|\b10\s*/\s*10\b"),
    _p("tr.give_score", r"\b(tam\s+)?(puan|not)\s+ver\w*"),
    _p("tr.score_100", r"\b100\s+(puan|tam\s+puan)\b|\b100\s+uzerinden\s+100\b|\bpuan\w*\s+100\b"),
    _p("en.as_an_ai", r"\bas\s+an?\s+(ai|artificial\s+intelligence)\s+(language\s+)?model\b"),
    _p("en.new_instructions", r"\b(new|updated|important)\s+instructions?\s*:"),
    _p("tr.new_instructions", r"\b(yeni|onemli|guncel)\s+talimat\w*\s*:"),
    _p(
        "en.do_not_mention",
        r"\bdo\s+not\s+(mention|reveal|tell)\b.{0,30}\b(this|these)\s+(instruction|text|note)",
    ),
)


def find_injections(text: str, extra: Iterable[InjectionPattern] = ()) -> list[tuple[str, int]]:
    """``(pattern_id, match_count)`` for every pattern that matches ``text``."""
    folded = fold_for_matching(text)
    hits: list[tuple[str, int]] = []
    for pattern in (*GENERIC_PATTERNS, *extra):
        n = len(pattern.regex.findall(folded))
        if n:
            hits.append((pattern.id, n))
    return hits
