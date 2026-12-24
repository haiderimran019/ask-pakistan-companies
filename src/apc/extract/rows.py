"""Turn a statement page's positioned words into rows of (label, note, current, prior).

Column assignment is by position, not by token order, because statements are laid out as
a grid:

    Label .......................  Note        2026          2025
                                               (Rupees in '000)
    Long-term financing            12     10,234,567     9,876,543

1. Words are grouped into lines by vertical position.
2. The year header line gives the column positions: the fiscal year and the year before.
   A header can hold several (year, year-1) pairs: landscape balance sheets put equity and
   liabilities on the left and assets on the right, each with its own columns. Each pair is
   a **panel**, and words are assigned to the panel they sit in.
3. In a panel, a number is assigned to the nearest column; note references and the label
   sit to the left of the columns.
4. Lines without numbers either continue a wrapped label or are section headings
   ("Non-current liabilities"). The current section is kept on each row because the same
   label can mean different things in different sections.

Values are kept exactly as printed (sign applied, not scaled); the unit scale is applied
when a value becomes a fact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from apc.extract.numbers import looks_like_note_ref, parse_number
from apc.parse.pdf import ParsedPage, Word

LINE_TOLERANCE = 3.0
MERGE_GAP = 1.5
LABEL_JOIN_GAP = 0.5  # runs that touch with no gap ("ASSE" "TS") are one word
BBox = tuple[float, float, float, float]

_SECTIONS = [
    ("non_current_liabilities", r"^non[- ]?current liabilities\b"),
    ("current_liabilities", r"^current liabilities\b"),
    ("non_current_assets", r"^non[- ]?current assets\b"),
    ("current_assets", r"^current assets\b"),
    ("equity", r"^(share capital and reserves|equity)\b(?! and liabilities)"),
    ("equity_and_liabilities", r"^equity and liabilities\b"),
    ("assets", r"^assets\b"),
    ("contingencies", r"^contingenc(y|ies)\b"),
]


@dataclass(frozen=True)
class Cell:
    raw: str
    value: Decimal
    is_dash: bool
    bbox: BBox


@dataclass(frozen=True)
class Column:
    key: str  # "current" or "prior"
    year: int
    x0: float
    x1: float
    restated: bool = False

    @property
    def center(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass(frozen=True)
class Panel:
    x_start: float
    x_end: float
    current: Column
    prior: Column

    @property
    def columns(self) -> tuple[Column, Column]:
        return (self.current, self.prior)

    @property
    def number_area_start(self) -> float:
        """Left edge of the number columns: half a column gap left of the current column."""
        gap = max(self.prior.center - self.current.center, 30.0)
        return self.current.center - gap * 0.75


@dataclass(frozen=True)
class Row:
    page_no: int
    line_no: int
    panel: int
    label: str
    note: str | None
    section: str | None
    cells: dict[str, Cell]
    label_bbox: BBox | None
    top: float

    @property
    def text(self) -> str:
        cells = " | ".join(f"{k}={c.raw}" for k, c in self.cells.items())
        return f"{self.label} [{self.note or ''}] {cells}"


@dataclass
class PageRows:
    page_no: int
    panels: list[Panel]
    rows: list[Row] = field(default_factory=list)
    header_top: float | None = None


def group_lines(words: list[Word], tolerance: float = LINE_TOLERANCE) -> list[list[Word]]:
    """Cluster words whose vertical centres are within `tolerance` points, left to right."""
    lines: list[list[Word]] = []
    centres: list[float] = []
    for w in sorted(words, key=lambda w: ((w.top + w.bottom) / 2, w.x0)):
        c = (w.top + w.bottom) / 2
        if lines and abs(c - centres[-1]) <= tolerance:
            lines[-1].append(w)
        else:
            lines.append([w])
            centres.append(c)
    return [sorted(ln, key=lambda w: w.x0) for ln in lines]


def _bbox(words: list[Word]) -> BBox:
    return (
        min(w.x0 for w in words),
        min(w.top for w in words),
        max(w.x1 for w in words),
        max(w.bottom for w in words),
    )


def detect_panels(
    lines: list[list[Word]], fiscal_year: int, page_width: float
) -> tuple[list[Panel], float | None]:
    """Find the year header line and build one panel per (fiscal_year, fiscal_year - 1) pair."""
    cur, prev = str(fiscal_year), str(fiscal_year - 1)
    for i, ln in enumerate(lines):
        years = [w for w in ln if w.text.strip("()*") in (cur, prev) and w.x0 > page_width * 0.3]
        pairs: list[tuple[Word, Word]] = []
        j = 0
        while j < len(years) - 1:
            a, b = years[j], years[j + 1]
            if a.text.strip("()*") == cur and b.text.strip("()*") == prev:
                pairs.append((a, b))
                j += 2
            else:
                j += 1
        if not pairs:
            continue
        below = [w for ln2 in lines[i + 1 : i + 4] for w in ln2] + [
            w for ln0 in lines[max(0, i - 2) : i] for w in ln0
        ]
        panels = []
        for k, (a, b) in enumerate(pairs):
            restated = any(
                w.text.lower().strip("()") == "restated" and w.x1 >= b.x0 - 15 and w.x0 <= b.x1 + 15
                for w in below
            )
            x_start = 0.0 if k == 0 else panels[-1].x_end
            x_end = page_width if k == len(pairs) - 1 else b.x1 + 8
            panels.append(
                Panel(
                    x_start,
                    x_end,
                    Column("current", fiscal_year, a.x0, a.x1),
                    Column("prior", fiscal_year - 1, b.x0, b.x1, restated),
                )
            )
        return panels, (ln[0].top if ln else None)
    return [], None


def _merge_adjacent(words: list[Word]) -> list[Word]:
    """Join tokens split inside one number, e.g. '(' '1,234' ')' or '1,234' ')'."""
    out: list[Word] = []
    for w in words:
        if out and w.x0 - out[-1].x1 <= MERGE_GAP:
            p = out[-1]
            out[-1] = Word(p.text + w.text, p.x0, min(p.top, w.top), w.x1, max(p.bottom, w.bottom))
        else:
            out.append(w)
    return out


def _join_label(words: list[Word]) -> str:
    """Label text in reading order; runs that touch (no gap) are glued, not spaced."""
    parts: list[tuple[str, float]] = []
    for w in sorted(words, key=lambda w: w.x0):
        if parts and w.x0 - parts[-1][1] <= LABEL_JOIN_GAP:
            parts[-1] = (parts[-1][0] + w.text, w.x1)
        else:
            parts.append((w.text, w.x1))
    return " ".join(t for t, _ in parts).strip()


def _section_of(label: str) -> str | None:
    t = re.sub(r"\s+", " ", label.lower()).strip(" :")
    for name, pat in _SECTIONS:
        if re.search(pat, t):
            return name
    return None


def parse_page_rows(
    page: ParsedPage, fiscal_year: int, panels: list[Panel] | None = None
) -> PageRows:
    """Rows of one statement page. Pass `panels` to reuse a previous page's layout."""
    lines = group_lines(page.words)
    found, header_top = detect_panels(lines, fiscal_year, page.width)
    panels = found or panels or []
    result = PageRows(page.page_no, panels, header_top=header_top)
    if not panels:
        return result
    sections: dict[int, str | None] = {}
    pending: dict[int, tuple[str, BBox]] = {}
    for line_no, ln in enumerate(lines):
        if header_top is not None and ln[0].top <= header_top + 1:
            continue
        for pi, panel in enumerate(panels):
            words = [w for w in ln if panel.x_start <= w.x0 < panel.x_end]
            if not words:
                continue
            left = [w for w in words if w.x1 <= panel.number_area_start]
            right_words = _merge_adjacent([w for w in words if w.x1 > panel.number_area_start])
            # A note column printed close to the figures falls inside the number area, but a
            # note reference still ends left of the current-year header, where no figure ends.
            late_notes = [
                w for w in right_words if looks_like_note_ref(w.text) and w.x1 < panel.current.x0
            ]
            right_words = [w for w in right_words if w not in late_notes]
            cells: dict[str, Cell] = {}
            stray: list[Word] = []
            for w in right_words:
                n = parse_number(w.text)
                if n is None:
                    stray.append(w)
                    continue
                col = min(panel.columns, key=lambda c: abs((w.x0 + w.x1) / 2 - c.center))
                if col.key in cells:  # two numbers in one column: not a statement row
                    stray.append(w)
                    continue
                cells[col.key] = Cell(n.raw, n.value, n.is_dash, (w.x0, w.top, w.x1, w.bottom))
            # Year-only or unit-only lines repeat the header; skip them.
            if not cells and all(
                w.text.strip("()'*") in (str(fiscal_year), str(fiscal_year - 1)) for w in words
            ):
                continue
            note_words = [w for w in left if looks_like_note_ref(w.text)]
            # A note sits after the label; a leading number like "1." is part of the label.
            note_words = [w for w in note_words if w is not left[0]] if len(left) > 1 else []
            note_words += late_notes
            label_words = [w for w in left if w not in note_words] + stray
            label = _join_label(label_words)
            if not cells:
                if not label:
                    continue
                section = _section_of(label)
                if section:
                    sections[pi] = section
                    pending.pop(pi, None)
                else:
                    prev = pending.get(pi)
                    text = f"{prev[0]} {label}" if prev else label
                    pending[pi] = (text, _bbox([*label_words]) if not prev else prev[1])
                continue
            prev = pending.pop(pi, None)
            if prev and (not label or label[:1].islower()):
                label = f"{prev[0]} {label}".strip()
            result.rows.append(
                Row(
                    page.page_no,
                    line_no,
                    pi,
                    label,
                    " ".join(w.text for w in note_words) or None,
                    sections.get(pi),
                    cells,
                    _bbox(label_words) if label_words else None,
                    ln[0].top,
                )
            )
    return result


def parse_statement_rows(pages: list[ParsedPage], fiscal_year: int) -> list[PageRows]:
    """Rows of a multi-page statement; continuation pages reuse the last layout found."""
    out: list[PageRows] = []
    panels: list[Panel] | None = None
    for p in pages:
        pr = parse_page_rows(p, fiscal_year, panels)
        panels = pr.panels or panels
        out.append(pr)
    return out
