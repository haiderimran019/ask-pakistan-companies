"""Turn PDF bytes into pages of words with bounding boxes.

Coordinates are PDF points with a **top-left origin** (x0, top, x1, bottom), the same
convention pdfplumber uses and the PDF viewer will use to draw highlights. Page width and
height are stored too, so the UI can scale boxes to any zoom level.

Native text is used whenever the page has a usable text layer. A page is sent to OCR only
when it has too little text or the text is garbled (e.g. "(cid:23)" glyph codes from fonts
without a Unicode map), so OCR cost is paid only where needed.
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from enum import StrEnum

import pdfplumber

PARSER_VERSION = "parse-v2"
MIN_NATIVE_CHARS = 40
MAX_GARBLED_RATIO = 0.20

_CID = re.compile(r"\(cid:\d+\)")
# A tab character drawn in a font without a Unicode map comes out as "(cid:9)". Some reports
# put one between every label, note and figure; it carries no text and must not make a
# readable page look garbled (which would send it to OCR or, without OCR, drop its words).
TAB_GLYPH = "(cid:9)"


class TextSource(StrEnum):
    NATIVE = "native"
    OCR = "ocr"
    NONE = "none"  # needed OCR, but OCR was unavailable or failed (page is quarantined)


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float
    conf: float | None = None  # OCR confidence 0-100; None for native text


@dataclass
class ParsedPage:
    page_no: int  # 1-based, matches what a PDF viewer shows
    width: float
    height: float
    words: list[Word] = field(default_factory=list)
    source: TextSource = TextSource.NATIVE
    ocr_reason: str | None = None
    ocr_confidence: float | None = None

    @property
    def text(self) -> str:
        return words_to_text(self.words)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["source"] = self.source.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> ParsedPage:
        words = [Word(**w) for w in d.pop("words")]
        return cls(words=words, **{**d, "source": TextSource(d["source"])})


OcrFn = Callable[[bytes, int, float, float], tuple[list[Word], float]]
"""(pdf_bytes, page_index, width_pt, height_pt) -> (words in PDF points, mean confidence)"""


def words_to_text(words: list[Word], line_tolerance: float = 3.0) -> str:
    """Rebuild reading-order text: group words into lines by their vertical position."""
    if not words:
        return ""
    ordered = sorted(words, key=lambda w: (round(w.top / line_tolerance), w.x0))
    lines: list[list[Word]] = []
    for w in ordered:
        if lines and abs(lines[-1][0].top - w.top) <= line_tolerance:
            lines[-1].append(w)
        else:
            lines.append([w])
    return "\n".join(" ".join(x.text for x in sorted(line, key=lambda w: w.x0)) for line in lines)


def needs_ocr(words: list[Word]) -> str | None:
    """Return a reason if the native text layer is unusable, else None."""
    text = " ".join(w.text for w in words)
    if len(text.replace(" ", "")) < MIN_NATIVE_CHARS:
        return f"only {len(text.replace(' ', ''))} native characters"
    garbled = sum(len(m) for m in _CID.findall(text)) + sum(
        1 for ch in text if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\t\n\r")
    )
    if garbled / max(len(text), 1) > MAX_GARBLED_RATIO:
        return f"garbled text layer ({garbled}/{len(text)} unreadable characters)"
    return None


def _not_tab_glyph(obj: dict) -> bool:
    return not (obj.get("object_type") == "char" and obj.get("text") == TAB_GLYPH)


def parse_pdf(
    data: bytes, *, ocr: OcrFn | None = None, pages: set[int] | None = None
) -> list[ParsedPage]:
    """Parse every page (or only `pages`, 1-based). OCR runs only on pages that need it."""
    out: list[ParsedPage] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, page in enumerate(pdf.pages):
            page_no = i + 1
            if pages is not None and page_no not in pages:
                continue
            raw = page.filter(_not_tab_glyph).extract_words(
                x_tolerance=1.5, y_tolerance=3, keep_blank_chars=False
            )
            words = [
                Word(
                    w["text"],
                    round(w["x0"], 2),
                    round(w["top"], 2),
                    round(w["x1"], 2),
                    round(w["bottom"], 2),
                )
                for w in raw
            ]
            parsed = ParsedPage(page_no, float(page.width), float(page.height), words)
            reason = needs_ocr(words)
            if reason:
                parsed.ocr_reason = reason
                if ocr is None:
                    parsed.words, parsed.source = [], TextSource.NONE
                else:
                    try:
                        ocr_words, conf = ocr(data, i, parsed.width, parsed.height)
                        parsed.words, parsed.source, parsed.ocr_confidence = (
                            ocr_words,
                            TextSource.OCR,
                            conf,
                        )
                    except Exception as e:  # recorded; the page is quarantined upstream
                        parsed.words, parsed.source = [], TextSource.NONE
                        parsed.ocr_reason = f"{reason}; OCR failed: {type(e).__name__}: {e}"
            page.flush_cache()  # keep memory flat on 300-page reports
            out.append(parsed)
    return out
