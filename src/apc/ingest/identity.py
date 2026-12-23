"""Check that a downloaded PDF is the report we think it is, before registering it.

Search-derived links can point at the wrong filing (another company, another year, a
quarterly report). The first pages of an annual report name the company and the year end,
so we require both:

- one of the company's aliases appears (punctuation and spacing ignored, so "D.G. Khan",
  "D. G. Khan" and "DG Khan" all match), and
- the fiscal year end appears ("June 30, 2026", "30 June 2026", "2025-26", "Annual Report
  2026"), and no *later* year end does. A FY2026 report also mentions June 30, 2025 as its
  comparative, so "mentions 2025" alone would wrongly accept it as the FY2025 report.

If the first pages carry almost no text (a scanned report), the result is UNVERIFIABLE: OCR
happens later, in the parse stage, so ingest quarantines it for a human to confirm.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

import pypdfium2 as pdfium

from apc.manifest import Company

CoverOcr = Callable[[bytes, int], str]
"""(pdf_bytes, page_index) -> OCR text of that page."""
OCR_COVER_PAGES = 4

MIN_TEXT_CHARS = 300


class IdentityStatus(StrEnum):
    VERIFIED = "verified"
    MISMATCH = "mismatch"
    UNVERIFIABLE = "unverifiable"


@dataclass(frozen=True)
class IdentityResult:
    status: IdentityStatus
    detail: str
    page_count: int


def first_pages_text(data: bytes, max_pages: int = 12) -> tuple[str, int]:
    pdf = pdfium.PdfDocument(data)
    try:
        n = len(pdf)
        parts = []
        for i in range(min(n, max_pages)):
            page = pdf[i]
            textpage = page.get_textpage()
            parts.append(textpage.get_text_range())
            textpage.close()
            page.close()
        return "\n".join(parts), n
    finally:
        pdf.close()


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _year_ends_mentioned(text: str, fy_end_month: int, *, reporting_only: bool = False) -> set[int]:
    """Year ends the text mentions.

    With `reporting_only`, only phrases that identify the period a report covers count:
    "year ended <date>", "as at <date>", "annual report <year>". Forward-looking phrases
    ("auditors for the year ending June 30, 2025", "budget for FY2024-25") are ignored, so
    an FY2024 report that looks ahead is not mistaken for an FY2025 one.
    """
    month = calendar.month_name[fy_end_month].lower()
    t = re.sub(r"\s+", " ", text.lower())
    years: set[int] = set()
    day = r"(?:3[01]|2[89])(?:st|th)?"
    lead = r"(?:year ended|period ended|as at|as on) " if reporting_only else ""
    for pat in (
        rf"{lead}{month},? ?{day},? ?(20\d\d)",  # June 30, 2026
        rf"{lead}{day} ?(?:of )?{month},? ?(20\d\d)",  # 30 June 2026 / 30th of June, 2026
        rf"{lead}\b{day}[-/.](?:0?{fy_end_month})[-/.](20\d\d)\b",  # 30-06-2026
    ):
        years.update(int(y) for y in re.findall(pat, t))
    years.update(int(y) for y in re.findall(r"annual report (20\d\d)", t))
    years.update(int(y) for y in re.findall(r"(20\d\d) annual report", t))
    if reporting_only:
        return years
    for a, b in re.findall(r"\b(20\d\d) ?[-\u2013/] ?(20\d\d|\d\d)\b", t):  # 2025-26, 2025-2026
        a_i, b_i = int(a), int(b) if len(b) == 4 else 2000 + int(b)
        if b_i == a_i + 1:
            years.add(b_i)
    return years


def check_text(text: str, company: Company, fiscal_year: int) -> tuple[IdentityStatus, str]:
    if len(text.strip()) < MIN_TEXT_CHARS:
        return IdentityStatus.UNVERIFIABLE, f"only {len(text.strip())} characters of text"
    squashed = _squash(text)
    if not any(_squash(a) in squashed for a in company.aliases):
        return IdentityStatus.MISMATCH, f"none of {list(company.aliases)} found in first pages"
    years = _year_ends_mentioned(text, company.fy_end_month)
    if fiscal_year not in years:
        return IdentityStatus.MISMATCH, f"FY{fiscal_year} year end not found (saw {sorted(years)})"
    reported = _year_ends_mentioned(text, company.fy_end_month, reporting_only=True)
    later = sorted(y for y in reported if y > fiscal_year)
    if later:
        return IdentityStatus.MISMATCH, f"mentions later year ends {later}: newer report?"
    return IdentityStatus.VERIFIED, f"name and FY{fiscal_year} year end found"


def check_identity(
    data: bytes, company: Company, fiscal_year: int, *, cover_ocr: CoverOcr | None = None
) -> IdentityResult:
    text, n = first_pages_text(data)
    status, detail = check_text(text, company, fiscal_year)
    if status == IdentityStatus.UNVERIFIABLE and cover_ocr is not None:
        ocr_text = "\n".join(cover_ocr(data, i) for i in range(min(n, OCR_COVER_PAGES)))
        status, detail = check_text(ocr_text, company, fiscal_year)
        detail = f"{detail} (via OCR of first {min(n, OCR_COVER_PAGES)} pages)"
    return IdentityResult(status, detail, n)
