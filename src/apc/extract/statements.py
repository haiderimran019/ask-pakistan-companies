"""Find the primary financial statements in a parsed annual report.

An annual report mentions "statement of financial position" dozens of times: in the
contents, the directors' report, six-year summaries, horizontal analysis, notes. A page is
treated as a primary statement only when:

1. a statement title appears in the **heading area** (top 30% of the page), and
2. the page is **table-like**: many numeric tokens and a fiscal-year column header, and
3. the heading is not an analysis/summary page ("horizontal analysis", "six years", ...).

The basis comes from the heading: "consolidated" -> consolidated; "unconsolidated",
"standalone", "separate", or no qualifier -> unconsolidated. ("unconsolidated" contains
"consolidated", so it is tested first.)
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from apc.extract.numbers import detect_unit_scale, parse_number
from apc.parse.pdf import ParsedPage, Word, words_to_text

DETECTOR_VERSION = "statements-v2"
HEADING_FRACTION = 0.30
MIN_NUMBERS = 12
# A heading line printed on at least this share of a report's pages is page furniture (a
# section tab or running header), not the page's title.
FURNITURE_SHARE = 0.5


class StatementType(StrEnum):
    BALANCE_SHEET = "balance_sheet"
    PROFIT_OR_LOSS = "profit_or_loss"
    CASH_FLOW = "cash_flow"


class Basis(StrEnum):
    UNCONSOLIDATED = "unconsolidated"
    CONSOLIDATED = "consolidated"


_TITLES: list[tuple[StatementType, re.Pattern[str]]] = [
    (StatementType.BALANCE_SHEET, re.compile(r"statement of financial position|balance sheet")),
    (
        StatementType.PROFIT_OR_LOSS,
        re.compile(r"statement of profit (or|and) loss|profit and loss account|income statement"),
    ),
    (StatementType.CASH_FLOW, re.compile(r"statement of cash flows?|cash flow statement")),
]
_EXCLUDE = re.compile(
    r"analysis|summary|six years|ten years|five years|at a glance|highlights|review|contents|"
    r"index|value added|wealth|ratios|quarterly|half year|interim|condensed|graphical|"
    r"statement of changes in equity|notes to (the )?(unconsolidated |consolidated )?financial"
)


@dataclass(frozen=True)
class StatementPage:
    page_no: int
    statement_type: StatementType
    basis: Basis
    unit_scale: int | None
    heading: str
    confidence: float
    x_range: tuple[float, float] | None = None  # set when the page holds two statements


@dataclass(frozen=True)
class StatementSection:
    statement_type: StatementType
    basis: Basis
    page_start: int
    page_end: int
    unit_scale: int | None
    heading: str
    confidence: float
    x_range: tuple[float, float] | None = None  # only the words with x0 in [start, end)

    @property
    def pages(self) -> range:
        return range(self.page_start, self.page_end + 1)


def heading_text(page: ParsedPage) -> str:
    top = [w for w in page.words if w.top < page.height * HEADING_FRACTION]
    return words_to_text(top)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def _heading_lines(page: ParsedPage) -> list[list[Word]]:
    """Heading-area words grouped into lines, as `words_to_text` groups them."""
    top = [w for w in page.words if w.top < page.height * HEADING_FRACTION]
    lines: list[list[Word]] = []
    for w in sorted(top, key=lambda w: (round(w.top / 3.0), w.x0)):
        if lines and abs(lines[-1][0].top - w.top) <= 3.0:
            lines[-1].append(w)
        else:
            lines.append([w])
    return lines


def _line_key(line: list[Word]) -> str:
    return _norm(" ".join(w.text for w in sorted(line, key=lambda w: w.x0)))


def page_furniture(pages: list[ParsedPage]) -> frozenset[str]:
    """Heading lines repeated on most pages that would trip the exclusion list.

    Some reports print a navigation tab strip ("... Business Model  Financial Analysis
    Governance ...") at the top of every page, statements included. Only lines that match
    `_EXCLUDE` by themselves are returned: a running "Notes to the financial statements"
    header split over two lines must keep excluding note pages.
    """
    counts: Counter[str] = Counter()
    for p in pages:
        counts.update({_line_key(ln) for ln in _heading_lines(p)})
    limit = max(len(pages) * FURNITURE_SHARE, 2)
    return frozenset(t for t, c in counts.items() if c >= limit and _EXCLUDE.search(t))


def _without_furniture(page: ParsedPage, furniture: frozenset[str]) -> ParsedPage:
    if not furniture:
        return page
    drop = {id(w) for ln in _heading_lines(page) if _line_key(ln) in furniture for w in ln}
    return replace(page, words=[w for w in page.words if id(w) not in drop]) if drop else page


def _year_header_top(page: ParsedPage, fiscal_year: int) -> float | None:
    """Top of the column header: the line holding both years ("2026   2025"); a title such
    as "For the year ended June 30, 2026" holds only one."""

    def tops(year: int) -> list[float]:
        return [w.top for w in page.words if w.text.strip("()*") == str(year)]

    prior = tops(fiscal_year - 1)
    header = [t for t in tops(fiscal_year) if any(abs(t - p) < 3 for p in prior)]
    return min(header) if header else None


def _basis(heading: str) -> Basis:
    h = heading.lower()
    if re.search(r"\bun-?consolidated\b|\bstandalone\b|\bseparate\b", h):
        return Basis.UNCONSOLIDATED
    if re.search(r"\bconsolidated\b", h):
        return Basis.CONSOLIDATED
    return Basis.UNCONSOLIDATED


def _numeric_count(words: Iterable[Word]) -> int:
    return sum(1 for w in words if parse_number(w.text) is not None and len(w.text) >= 3)


def header_text(page: ParsedPage, fiscal_year: int) -> str:
    """Text from the top of the page down to just below the year header line.

    The unit ("Rupees in '000", or a plain "Rupees" under each year) is printed there; reading
    only this region keeps a footnote or a note reference to "thousand" from changing it.
    """

    anchor = _year_header_top(page, fiscal_year)
    limit = anchor + 30 if anchor is not None else page.height * HEADING_FRACTION
    return words_to_text([w for w in page.words if w.top <= limit])


def classify_page(page: ParsedPage, fiscal_year: int) -> StatementPage | None:
    heading = heading_text(page)
    h = re.sub(r"\s+", " ", heading.lower())
    # The title is printed above the column header. Below it, "statement of profit or loss"
    # is a row label ("items that will not be reclassified to statement of profit or loss").
    anchor = _year_header_top(page, fiscal_year)
    title = _norm(
        words_to_text(
            [
                w
                for w in page.words
                if w.top < page.height * HEADING_FRACTION and (anchor is None or w.top < anchor)
            ]
        )
    )
    stype = next((t for t, pat in _TITLES if pat.search(title)), None)
    if stype is None or _EXCLUDE.search(h):
        return None
    numbers = _numeric_count(page.words)
    if numbers < MIN_NUMBERS:
        return None
    years = {w.text.strip() for w in page.words}
    has_year_header = str(fiscal_year) in years or str(fiscal_year) in h
    confidence = 0.6 + (0.2 if has_year_header else 0) + (0.2 if numbers >= 30 else 0.1)
    if not has_year_header:
        confidence -= 0.2
    return StatementPage(
        page.page_no,
        stype,
        _basis(heading),
        detect_unit_scale(header_text(page, fiscal_year)),
        heading.strip(),
        round(confidence, 2),
    )


def classify_regions(
    page: ParsedPage, fiscal_year: int, furniture: frozenset[str] = frozenset()
) -> list[StatementPage]:
    """Statements on one page: usually one, two on a landscape spread.

    Some reports print two statements side by side on a landscape page (financial position
    | profit or loss), each with its own title and year columns. Each half is classified on
    its own; when the halves hold different statements both are returned, each with its
    x-range. Otherwise the page is classified whole (a landscape balance sheet with assets
    on one side and equity and liabilities on the other is one statement).
    """
    page = _without_furniture(page, furniture)
    if page.width > page.height:
        mid = page.width / 2
        halves = []
        for x0, x1 in ((0.0, mid), (mid, page.width)):
            sub = replace(page, words=[w for w in page.words if x0 <= w.x0 < x1])
            sp = classify_page(sub, fiscal_year)
            halves.append(replace(sp, x_range=(x0, x1)) if sp else None)
        a, b = halves
        if a and b and a.statement_type != b.statement_type:
            return [a, b]
    sp = classify_page(page, fiscal_year)
    return [sp] if sp else []


def find_statements(pages: list[ParsedPage], fiscal_year: int) -> list[StatementSection]:
    """Classify pages and merge consecutive pages of the same statement into sections.

    A balance sheet often continues onto the next page without repeating the full title
    ("... continued" or only the equity-and-liabilities half), so a page directly after a
    balance-sheet page that has a year header and many numbers but no title is treated as
    its continuation.
    """
    by_no = {p.page_no: p for p in pages}
    furniture = page_furniture(pages)
    found = [sp for p in pages for sp in classify_regions(p, fiscal_year, furniture)]
    sections: list[StatementSection] = []
    for sp in found:
        last = sections[-1] if sections else None
        if (
            last
            and last.statement_type == sp.statement_type
            and last.basis == sp.basis
            and last.x_range == sp.x_range
            and sp.page_no == last.page_end + 1
        ):
            sections[-1] = StatementSection(
                last.statement_type,
                last.basis,
                last.page_start,
                sp.page_no,
                last.unit_scale or sp.unit_scale,
                last.heading,
                min(last.confidence, sp.confidence),
                last.x_range,
            )
        else:
            sections.append(
                StatementSection(
                    sp.statement_type,
                    sp.basis,
                    sp.page_no,
                    sp.page_no,
                    sp.unit_scale,
                    sp.heading,
                    sp.confidence,
                    sp.x_range,
                )
            )
    # Untitled continuation pages of a balance sheet: the year header is repeated and the
    # page carries the other half of the statement (assets, or equity and liabilities).
    out = []
    for s in sections:
        end = s.page_end
        nxt = by_no.get(end + 1)
        unit = s.unit_scale
        if (
            s.statement_type == StatementType.BALANCE_SHEET
            and s.x_range is None
            and nxt is not None
            and not any(x.page_no == end + 1 for x in found)
            and _numeric_count(nxt.words) >= MIN_NUMBERS
            and any(w.text.strip("()*") == str(fiscal_year) for w in nxt.words)
            and re.search(
                r"equity and liabilities|total liabilities|share capital|\b(non[- ]?current |"
                r"current )?assets\b",
                nxt.text.lower(),
            )
        ):
            end += 1
            nxt_unit = detect_unit_scale(header_text(nxt, fiscal_year))
            if unit is None:
                unit = nxt_unit
        out.append(
            StatementSection(
                s.statement_type,
                s.basis,
                s.page_start,
                end,
                unit,
                s.heading,
                s.confidence,
                s.x_range,
            )
        )
    return out


def primary_sections(
    sections: list[StatementSection], basis: Basis = Basis.UNCONSOLIDATED
) -> dict[StatementType, StatementSection]:
    """Pick one section per statement type for the basis.

    Primary statements are printed together (financial position, profit or loss, other
    comprehensive income, changes in equity, cash flows), while a stray table titled
    "Balance sheet" can appear anywhere. So the profit or loss statement is chosen first
    (one that directly follows a balance sheet, then highest confidence, then earliest), and
    the balance sheet and cash flow statement are the ones nearest to it, before and after
    it respectively. A notice table or a note that quotes "statement of profit or loss" is
    not printed right after the statement of financial position.
    """
    mine = [s for s in sections if s.basis == basis]

    def best_of(cands: list[StatementSection]) -> StatementSection | None:
        return max(cands, key=lambda s: (s.confidence, -s.page_start), default=None)

    def of(t: StatementType) -> list[StatementSection]:
        return [s for s in mine if s.statement_type is t]

    out: dict[StatementType, StatementSection] = {}
    balance_sheets = of(StatementType.BALANCE_SHEET)

    def follows_balance_sheet(s: StatementSection) -> bool:
        # 0: side by side on one landscape page; up to 2: the next page or the one after.
        return any(0 <= s.page_start - b.page_end <= 2 for b in balance_sheets)

    pl = max(
        of(StatementType.PROFIT_OR_LOSS),
        key=lambda s: (follows_balance_sheet(s), s.confidence, -s.page_start),
        default=None,
    )
    if pl is None:
        for t in (StatementType.BALANCE_SHEET, StatementType.CASH_FLOW):
            if (b := best_of(of(t))) is not None:
                out[t] = b
        return out
    out[StatementType.PROFIT_OR_LOSS] = pl
    # <=: on a landscape spread the balance sheet shares the profit or loss page.
    before = [s for s in of(StatementType.BALANCE_SHEET) if s.page_start <= pl.page_start]
    bs = max(before, key=lambda s: (s.page_start, s.confidence), default=None) or best_of(
        of(StatementType.BALANCE_SHEET)
    )
    if bs is not None:
        out[StatementType.BALANCE_SHEET] = bs
    after = [s for s in of(StatementType.CASH_FLOW) if s.page_start > pl.page_start]
    cf = min(after, key=lambda s: (s.page_start, -s.confidence), default=None) or best_of(
        of(StatementType.CASH_FLOW)
    )
    if cf is not None:
        out[StatementType.CASH_FLOW] = cf
    return out
