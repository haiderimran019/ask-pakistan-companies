"""Turn PDF bytes into pages of words with bounding boxes.

Coordinates are PDF points with a **top-left origin** (x0, top, x1, bottom), the same
convention pdfplumber uses and the PDF viewer will use to draw highlights. Page width and
height are stored too, so the UI can scale boxes to any zoom level.

Only the native text layer is read. A page with too little text or a garbled layer (e.g.
"(cid:23)" glyph codes from fonts without a Unicode map) keeps no words, so a statement on a
scanned page shows as "not found" instead of as garbage.
"""

from __future__ import annotations

import io
import re
from dataclasses import asdict, dataclass, field

import pdfplumber

PARSER_VERSION = "parse-v2"
MIN_NATIVE_CHARS = 40
MAX_GARBLED_RATIO = 0.20

_CID = re.compile(r"\(cid:\d+\)")
# A tab character drawn in a font without a Unicode map comes out as "(cid:9)". Some reports
# put one between every label, note and figure; it carries no text and must not make a
# readable page look garbled (which would drop its words).
TAB_GLYPH = "(cid:9)"


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass
class ParsedPage:
    page_no: int  # 1-based, matches what a PDF viewer shows
    width: float
    height: float
    words: list[Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return words_to_text(self.words)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> ParsedPage:
        # Pages cached before OCR was removed also carry "source", "ocr_reason",
        # "ocr_confidence" and a per-word "conf". Nothing reads them: dropped, so those
        # caches still load without a re-parse.
        words = [Word(**{k: v for k, v in w.items() if k != "conf"}) for w in d["words"]]
        return cls(d["page_no"], d["width"], d["height"], words)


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


def unusable_reason(words: list[Word]) -> str | None:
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


def parse_pdf(data: bytes) -> list[ParsedPage]:
    """Parse every page. A page without a usable text layer keeps no words."""
    out: list[ParsedPage] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page_no, page in enumerate(pdf.pages, start=1):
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
            if unusable_reason(words):  # scanned or garbled: keep no words
                words = []
            out.append(ParsedPage(page_no, float(page.width), float(page.height), words))
            page.flush_cache()  # keep memory flat on 300-page reports
    return out
