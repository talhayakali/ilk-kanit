"""Fixture PDFs generated at test time with reportlab (BSD)."""

from __future__ import annotations

import io
import os
from dataclasses import dataclass, field

import reportlab
from reportlab.lib import pdfencrypt
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

_FONT = "Vera"
pdfmetrics.registerFont(
    TTFont(_FONT, os.path.join(os.path.dirname(reportlab.__file__), "fonts", "Vera.ttf"))
)


@dataclass
class Text:
    text: str
    x: float = 72
    y: float = 760
    size: float = 11
    color: tuple[float, float, float] = (0, 0, 0)
    render_mode: int = 0
    font: str = _FONT


@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float
    color: tuple[float, float, float]


@dataclass
class Page:
    texts: list[Text] = field(default_factory=list)
    rects: list[Rect] = field(default_factory=list)  # drawn below the text
    covers: list[Rect] = field(default_factory=list)  # drawn on top of the text


def page(*lines: str, start_y: float = 760) -> Page:
    return Page([Text(line, y=start_y - 16 * i) for i, line in enumerate(lines)])


def make_pdf(
    pages: list[Page],
    *,
    user_password: str | None = None,
    owner_password: str | None = None,
    cropbox: tuple[float, float, float, float] | None = None,
    form_field: bool = False,
) -> bytes:
    buf = io.BytesIO()
    encrypt = None
    if user_password is not None or owner_password is not None:
        encrypt = pdfencrypt.StandardEncryption(user_password or "", owner_password or "owner")
    c = canvas.Canvas(buf, pagesize=A4, encrypt=encrypt)
    for p in pages:
        if cropbox is not None:
            c.setCropBox(cropbox)
        for r in p.rects:
            c.setFillColorRGB(*r.color)
            c.rect(r.x, r.y, r.w, r.h, stroke=0, fill=1)
        for t in p.texts:
            obj = c.beginText(t.x, t.y)
            obj.setFont(t.font, t.size)
            obj.setFillColorRGB(*t.color)
            # Text render mode persists across text objects in PDF; reportlab only emits
            # it when it changes, so write it explicitly every time.
            obj._code.append(f"{t.render_mode} Tr")
            obj.textLine(t.text)
            c.drawText(obj)
        for r in p.covers:
            c.setFillColorRGB(*r.color)
            c.rect(r.x, r.y, r.w, r.h, stroke=0, fill=1)
        if form_field:
            c.acroForm.textfield(name="f1", x=72, y=100, width=200, height=20)
        c.showPage()
    c.save()
    return buf.getvalue()


def raw_pdf_with_javascript_and_attachment() -> bytes:
    """A minimal hand-written PDF whose catalog has a JavaScript OpenAction and an
    EmbeddedFiles name tree, plus one line of visible text."""
    stream = b"BT /F1 12 Tf 72 720 Td (Hello world from the report) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R /OpenAction << /S /JavaScript /JS (app.alert(1)) >>"
        b" /Names << /EmbeddedFiles << /Names [(a.txt) 6 0 R] >> >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Filespec /F (a.txt) /EF << /F 7 0 R >> >>",
        b"<< /Type /EmbeddedFile /Length 5 >>\nstream\nhello\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out.getvalue()
