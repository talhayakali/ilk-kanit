"""Detect text drawn with an invisible text render mode (PDF ``Tr 3``, and ``7``).

pdfplumber's character dicts do not carry the text render mode, so this runs a
separate pdfminer pass with a device that records ``textstate.render`` for each
character, and returns the positions of characters drawn invisibly.
"""

from __future__ import annotations

import io
from typing import Any

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LAParams, LTChar, LTContainer, LTItem
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage

INVISIBLE_MODES = frozenset({3, 7})  # 3 = neither fill nor stroke; 7 = clip only

CharKey = tuple[str, float, float]  # (text, x0, y0) rounded


def char_key(text: str, x0: float, y0: float) -> CharKey:
    return (text, round(float(x0), 1), round(float(y0), 1))


class _RenderModeAggregator(PDFPageAggregator):
    _mode: int = 0

    def render_string(self, textstate: Any, *args: Any, **kwargs: Any) -> None:
        self._mode = int(getattr(textstate, "render", 0) or 0)
        super().render_string(textstate, *args, **kwargs)

    def render_char(self, *args: Any, **kwargs: Any) -> float:
        adv: float = super().render_char(*args, **kwargs)
        objs = getattr(self.cur_item, "_objs", None)
        if objs:
            last = objs[-1]
            if isinstance(last, LTChar):
                last.render_mode = self._mode  # type: ignore[attr-defined]
        return adv


def _walk(item: LTItem, out: set[CharKey]) -> None:
    if isinstance(item, LTChar):
        if getattr(item, "render_mode", 0) in INVISIBLE_MODES:
            out.add(char_key(item.get_text(), item.x0, item.y0))
    elif isinstance(item, LTContainer):
        for child in item:
            _walk(child, out)


def invisible_mode_chars(data: bytes, max_pages: int) -> list[set[CharKey]]:
    """Per page (0-based), the keys of characters drawn with an invisible render mode."""
    rsrc = PDFResourceManager()
    device = _RenderModeAggregator(rsrc, laparams=LAParams())
    interpreter = PDFPageInterpreter(rsrc, device)
    result: list[set[CharKey]] = []
    for i, page in enumerate(PDFPage.get_pages(io.BytesIO(data))):
        if i >= max_pages:
            break
        interpreter.process_page(page)
        keys: set[CharKey] = set()
        _walk(device.get_result(), keys)
        result.append(keys)
    return result
