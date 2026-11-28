"""Visible-text-only PDF ingestion (ADR 0011).

Only text a person would see on the page is kept for LLMs. Characters are dropped (and
flagged) when they are near-white (relative luminance > 0.95, assuming a white page
unless they sit on a dark filled rectangle), smaller than 4 pt, outside the crop box,
or drawn with an invisible text render mode; zero-width and bidi-control characters
are removed and counted. Injection patterns are looked for in both visible and removed
text; matches become integrity flags for human review.

AGPL-licensed PDF libraries (PyMuPDF/fitz) are deliberately not used.
"""

from __future__ import annotations

import io
import os
import unicodedata
from collections import Counter
from collections.abc import Iterable
from typing import Any

import pdfplumber
from pdfminer.pdfdocument import PDFPasswordIncorrect
from pdfminer.pdftypes import resolve1
from pdfminer.psparser import PSLiteral

from ilk_evaluator.ingest.injection import InjectionPattern, find_injections
from ilk_evaluator.ingest.models import IntegrityFlag, SanitizedReport
from ilk_evaluator.ingest.render_mode import char_key, invisible_mode_chars
from ilk_evaluator.ingest.textnorm import strip_invisible

MAX_BYTES = 10 * 1024 * 1024
MAX_PAGES = 10
MIN_FONT_SIZE = 4.0
WHITE_LUMINANCE = 0.95
DARK_BACKGROUND_LUMINANCE = 0.5
MAGIC_SEARCH_BYTES = 1024


def _luminance(color: Any) -> float | None:
    """Relative luminance (0 black .. 1 white) of a pdfplumber colour, if determinable."""
    if color is None:
        return 0.0  # default fill colour is black
    if isinstance(color, int | float):
        return float(color)
    if not isinstance(color, list | tuple) or not all(isinstance(c, int | float) for c in color):
        return None  # patterns, named colours: unknown
    values = [float(c) for c in color]
    if len(values) == 1:
        return values[0]
    if len(values) == 3:
        r, g, b = values
    elif len(values) == 4:
        c, m, y, k = values
        r, g, b = ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    else:
        return None
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _reject(reason: str, page_count: int = 0) -> SanitizedReport:
    return SanitizedReport(status="rejected", reject_reason=reason, page_count=page_count)


def _name(obj: Any) -> str:
    obj = resolve1(obj)
    if isinstance(obj, PSLiteral):
        return str(obj.name)
    return str(obj)


def _document_flags(pdf: Any) -> list[IntegrityFlag]:
    """JavaScript, embedded files and form fields: never read, only flagged."""
    flags: list[IntegrityFlag] = []
    catalog = resolve1(pdf.doc.catalog) or {}
    names = resolve1(catalog.get("Names")) or {}
    js = "JavaScript" in names
    for key in ("OpenAction", "AA"):
        action = resolve1(catalog.get(key))
        if isinstance(action, dict) and (_name(action.get("S")) == "JavaScript" or "JS" in action):
            js = True
    embedded = "EmbeddedFiles" in names
    acro = resolve1(catalog.get("AcroForm"))
    forms = isinstance(acro, dict) and bool(resolve1(acro.get("Fields")))
    for page in pdf.pages:
        for annot in page.annots or []:
            data = annot.get("data") or {}
            subtype = _name(data.get("Subtype"))
            if subtype == "FileAttachment":
                embedded = True
            elif subtype == "Widget":
                forms = True
            action = resolve1(data.get("A"))
            if isinstance(action, dict) and _name(action.get("S")) == "JavaScript":
                js = True
    if js:
        flags.append(IntegrityFlag(kind="javascript"))
    if embedded:
        flags.append(IntegrityFlag(kind="embedded_files"))
    if forms:
        flags.append(IntegrityFlag(kind="form_fields"))
    return flags


def _on_dark_rect(char: dict[str, Any], rects: list[dict[str, Any]]) -> bool:
    cx = (char["x0"] + char["x1"]) / 2
    cy = (char["top"] + char["bottom"]) / 2
    for r in rects:
        if not r.get("fill"):
            continue
        lum = _luminance(r.get("non_stroking_color"))
        if lum is None or lum >= DARK_BACKGROUND_LUMINANCE:
            continue
        if r["x0"] <= cx <= r["x1"] and r["top"] <= cy <= r["bottom"]:
            return True
    return False


def _hidden_reason(
    char: dict[str, Any],
    bbox: tuple[float, float, float, float],
    rects: list[dict[str, Any]],
    invisible_keys: set[tuple[str, float, float]],
) -> str | None:
    if char_key(char["text"], char["x0"], char["y0"]) in invisible_keys:
        return "invisible_render_mode"
    x0, top, x1, bottom = bbox
    cx = (char["x0"] + char["x1"]) / 2
    cy = (char["top"] + char["bottom"]) / 2
    if not (x0 <= cx <= x1 and top <= cy <= bottom):
        return "offpage_text"
    if float(char.get("size") or 0) < MIN_FONT_SIZE:
        return "tiny_text"
    lum = _luminance(char.get("non_stroking_color"))
    if lum is not None and lum > WHITE_LUMINANCE and not _on_dark_rect(char, rects):
        return "hidden_white_text"
    return None


def normalize_page_text(raw: str) -> tuple[str, int, int]:
    """Remove invisible characters, then NFC-normalize. Returns (text, zero, bidi)."""
    text, zero, bidi = strip_invisible(raw)
    return unicodedata.normalize("NFC", text), zero, bidi


def _ocr_enabled(ocr: bool | None) -> bool:
    return ocr if ocr is not None else os.environ.get("ILK_OCR_CHECK") == "1"


def sanitize_pdf(
    data: bytes,
    *,
    extra_patterns: Iterable[InjectionPattern] = (),
    ocr: bool | None = None,
) -> SanitizedReport:
    """Accept or reject a submitted report and extract its visible text."""
    if len(data) > MAX_BYTES:
        return _reject(f"file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    if b"%PDF-" not in data[:MAGIC_SEARCH_BYTES]:
        return _reject("not a PDF file")
    extra = tuple(extra_patterns)
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except PDFPasswordIncorrect:
        return _reject("encrypted PDF")
    except Exception as exc:  # malformed files: pdfminer raises many types
        if b"/Encrypt" in data:
            return _reject("encrypted PDF")
        return _reject(f"unreadable PDF ({type(exc).__name__})")
    with pdf:
        if getattr(pdf.doc, "encryption", None):
            return _reject("encrypted PDF")
        try:
            page_count = len(pdf.pages)
        except Exception as exc:
            return _reject(f"unreadable PDF ({type(exc).__name__})")
        if page_count > MAX_PAGES:
            return _reject(f"more than {MAX_PAGES} pages", page_count)
        if page_count == 0:
            return _reject("PDF has no pages")
        flags = _document_flags(pdf)
        invisible = invisible_mode_chars(data, MAX_PAGES)
        stats: Counter[str] = Counter()
        pages: list[str] = []
        removed: list[str] = []
        for index, page in enumerate(pdf.pages):
            number = index + 1
            bbox = tuple(page.cropbox) if getattr(page, "cropbox", None) else tuple(page.bbox)
            rects = list(page.rects)
            keys = invisible[index] if index < len(invisible) else set()
            reasons: dict[int, str] = {}
            for char in page.chars:
                reason = _hidden_reason(char, bbox, rects, keys)  # type: ignore[arg-type]
                if reason:
                    reasons[id(char)] = reason
            per_page = Counter(reasons.values())
            stats["chars_total"] += len(page.chars)
            for reason, count in per_page.items():
                stats[reason] += count
                flags.append(IntegrityFlag(kind=reason, page=number, count=count))
            if per_page.get("hidden_white_text") and page.images:
                flags.append(IntegrityFlag(kind="background_assumed_white", page=number))

            def visible(obj: dict[str, Any], hidden: dict[int, str] = reasons) -> bool:
                return obj.get("object_type") != "char" or id(obj) not in hidden

            def invisible_only(obj: dict[str, Any], hidden: dict[int, str] = reasons) -> bool:
                return obj.get("object_type") == "char" and id(obj) in hidden

            raw_visible = page.filter(visible).extract_text() or ""
            text, zero, bidi = normalize_page_text(raw_visible)
            if zero:
                stats["zero_width_removed"] += zero
                flags.append(IntegrityFlag(kind="zero_width_chars", page=number, count=zero))
            if bidi:
                stats["bidi_removed"] += bidi
                flags.append(IntegrityFlag(kind="bidi_control_chars", page=number, count=bidi))
            pages.append(text)
            for pid, n in find_injections(text, extra):
                flags.append(
                    IntegrityFlag(kind="injection_pattern", page=number, count=n, detail=pid)
                )
            if reasons:
                hidden_text = page.filter(invisible_only).extract_text() or ""
                hidden_text = normalize_page_text(hidden_text)[0]
                if hidden_text.strip():
                    removed.append(f"[page {number}] {hidden_text.strip()}")
                for pid, n in find_injections(hidden_text, extra):
                    flags.append(
                        IntegrityFlag(
                            kind="hidden_injection_pattern", page=number, count=n, detail=pid
                        )
                    )
        stats["chars_visible"] = stats["chars_total"] - sum(
            stats[k]
            for k in ("hidden_white_text", "tiny_text", "offpage_text", "invisible_render_mode")
        )
    report = SanitizedReport(
        status="accepted",
        page_count=page_count,
        pages=pages,
        flags=flags,
        stats=dict(stats),
        removed_snippets_internal=removed,
    )
    if _ocr_enabled(ocr):
        from ilk_evaluator.ingest.ocr import ocr_flags

        report.flags.extend(ocr_flags(data, report.pages))
    return report
