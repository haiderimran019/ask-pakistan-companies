"""OCR for pages without a usable text layer: pdfium renders, Tesseract reads.

Tesseract's TSV output gives one row per word with a pixel box and a confidence. Boxes are
converted back to PDF points (top-left origin) so OCR'd and native words share one
coordinate system and the viewer can highlight either.

Tesseract is a system binary. It is installed in the pipeline container. On a machine
without it, `tesseract_available()` is False and pages that need OCR are quarantined with
reason `ocr_unavailable` instead of being silently skipped.
"""

from __future__ import annotations

import csv
import io
import shutil
import subprocess

import pypdfium2 as pdfium

from apc.parse.pdf import Word

OCR_DPI = 300
TESSERACT_TIMEOUT_S = 120


def tesseract_available() -> bool:
    return shutil.which("tesseract") is not None


def render_page_png(data: bytes, page_index: int, dpi: int = OCR_DPI) -> bytes:
    pdf = pdfium.PdfDocument(data)
    try:
        page = pdf[page_index]
        image = page.render(scale=dpi / 72).to_pil()
        page.close()
    finally:
        pdf.close()
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def parse_tesseract_tsv(tsv: str, *, dpi: int = OCR_DPI, min_conf: float = 0.0) -> list[Word]:
    scale = 72 / dpi
    words: list[Word] = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5":  # 5 = word
            continue
        text = (row.get("text") or "").strip()
        conf = float(row.get("conf") or -1)
        if not text or conf < min_conf:
            continue
        left, top = float(row["left"]), float(row["top"])
        width, height = float(row["width"]), float(row["height"])
        words.append(
            Word(
                text,
                round(left * scale, 2),
                round(top * scale, 2),
                round((left + width) * scale, 2),
                round((top + height) * scale, 2),
                conf=conf,
            )
        )
    return words


def tesseract_ocr(
    data: bytes, page_index: int, width: float, height: float
) -> tuple[list[Word], float]:
    """OcrFn implementation. Raises if Tesseract fails, so the caller can quarantine."""
    exe = shutil.which("tesseract")
    if exe is None:
        raise RuntimeError("tesseract not installed")
    png = render_page_png(data, page_index)
    proc = subprocess.run(  # noqa: S603 (fixed argv, resolved executable, no shell)
        [exe, "stdin", "stdout", "-l", "eng", "--psm", "3", "tsv"],
        input=png,
        capture_output=True,
        timeout=TESSERACT_TIMEOUT_S,
        check=True,
    )
    words = parse_tesseract_tsv(proc.stdout.decode("utf-8", "replace"))
    confs = [w.conf for w in words if w.conf is not None and w.conf >= 0]
    return words, round(sum(confs) / len(confs), 1) if confs else 0.0


def tesseract_cover_text(data: bytes, page_index: int) -> str:
    """CoverOcr implementation for the ingest identity check (text only, lower resolution)."""
    exe = shutil.which("tesseract")
    if exe is None:
        raise RuntimeError("tesseract not installed")
    png = render_page_png(data, page_index, dpi=200)
    proc = subprocess.run(  # noqa: S603 (fixed argv, resolved executable, no shell)
        [exe, "stdin", "stdout", "-l", "eng", "--psm", "3"],
        input=png,
        capture_output=True,
        timeout=TESSERACT_TIMEOUT_S,
        check=True,
    )
    return proc.stdout.decode("utf-8", "replace")
