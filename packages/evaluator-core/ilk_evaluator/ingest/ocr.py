"""Optional OCR cross-check (``ILK_OCR_CHECK=1``).

Each page is rendered with ``pypdfium2`` and read with the ``tesseract`` command
(``tur+eng``). Long runs of text-layer words that OCR cannot find on the rendered page
are flagged as possible hidden text. Needs ``pip install ilk-evaluator-core[ocr]`` and
a system ``tesseract`` with Turkish data; if either is missing, no flags are produced.
"""

from __future__ import annotations

import io
import shutil
import subprocess

from ilk_evaluator.ingest.models import IntegrityFlag
from ilk_evaluator.ingest.textnorm import fold_for_matching

WINDOW_WORDS = 6
MIN_MISSING_SHARE = 0.6
RENDER_SCALE = 2.0


def tesseract_available() -> bool:
    if shutil.which("tesseract") is None:
        return False
    try:
        out = subprocess.run(
            ["tesseract", "--list-langs"],  # noqa: S607 (found via shutil.which) capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    langs = set(out.stdout.split())
    return {"tur", "eng"} <= langs


def _ocr_page_texts(data: bytes) -> list[str] | None:
    try:
        import pypdfium2
    except ImportError:
        return None
    if not tesseract_available():
        return None
    texts: list[str] = []
    pdf = pypdfium2.PdfDocument(data)
    try:
        for page in pdf:
            image = page.render(scale=RENDER_SCALE).to_pil()
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            out = subprocess.run(
                ["tesseract", "stdin", "stdout", "-l", "tur+eng"],  # noqa: S607
                input=buf.getvalue(),
                capture_output=True,
                timeout=60,
                check=False,
            )
            texts.append(out.stdout.decode("utf-8", errors="replace"))
    finally:
        pdf.close()
    return texts


def missing_runs(text_layer: str, ocr_text: str) -> int:
    """Number of non-overlapping ``WINDOW_WORDS``-word runs mostly absent from OCR."""
    words = fold_for_matching(text_layer).split()
    seen = set(fold_for_matching(ocr_text).split())
    runs = 0
    i = 0
    while i + WINDOW_WORDS <= len(words):
        window = words[i : i + WINDOW_WORDS]
        missing = sum(1 for w in window if w not in seen)
        if missing / WINDOW_WORDS >= MIN_MISSING_SHARE:
            runs += 1
            i += WINDOW_WORDS
        else:
            i += 1
    return runs


def ocr_flags(data: bytes, pages: list[str]) -> list[IntegrityFlag]:
    texts = _ocr_page_texts(data)
    if texts is None:
        return []
    flags: list[IntegrityFlag] = []
    for number, (layer, seen) in enumerate(zip(pages, texts, strict=False), start=1):
        runs = missing_runs(layer, seen)
        if runs:
            flags.append(IntegrityFlag(kind="ocr_mismatch", page=number, count=runs))
    return flags
