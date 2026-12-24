"""Regression tests for layout faults found when extraction ran over all 24 reports.

Word positions are copied from the real pages named in each test; every figure is made up.
"""

from decimal import Decimal

import pytest

from apc.extract.rows import Cell, Row, parse_page_rows
from apc.extract.rules import BS, RULES, StatementRows, apply_rules, grand_total, normalise_label
from apc.extract.statements import (
    Basis,
    StatementSection,
    StatementType,
    classify_page,
    find_statements,
    primary_sections,
)
from apc.parse.pdf import TAB_GLYPH, Word, _not_tab_glyph, needs_ocr
from tests.page_factory import line, page, right

# --- A note column printed inside the number area (CHCC, POWER, BWCL, PIOC) -----------------


def test_note_column_close_to_current_year_is_a_note_not_a_value():
    """CHCC FY2024 p235: 'Note' ends inside the computed number area."""
    header = line(115, (368, "Note")) + right(439, 115, "2026") + right(515, 115, "2025")
    unit = line(138, (433, "(Rupees in '000)"))
    rev = (
        line(172, (72, "Turnover - net"), (372, "29"))
        + right(457, 172, "38,433,747")
        + right(534, 172, "37,386,186")
    )
    imp = (
        line(186, (72, "Net impairment loss"), (370, "27.1"))
        + right(460, 186, "(357,191)")
        + right(536, 186, "(191,421)")
    )
    gp = (
        line(200, (72, "Gross profit"))
        + right(457, 200, "11,840,386")
        + right(534, 200, "10,136,813")
    )
    p = page(235, line(68, (66, "STATEMENT OF PROFIT OR LOSS")), header, unit, rev, imp, gp)
    pr = parse_page_rows(p, 2026)
    assert pr.panels[0].number_area_start < 382  # the note does end inside the number area
    rows = {r.label: r for r in pr.rows}
    assert set(rows) == {"Turnover - net", "Net impairment loss", "Gross profit"}
    assert rows["Turnover - net"].note == "29"
    assert rows["Turnover - net"].cells["current"].value == Decimal("38433747")
    assert rows["Turnover - net"].cells["prior"].value == Decimal("37386186")
    assert rows["Net impairment loss"].note == "27.1"
    assert rows["Net impairment loss"].cells["current"].value == Decimal("-357191")


def test_note_close_to_right_aligned_figures_under_left_set_headers():
    """PIOC FY2024 p124: year headers sit left of the right-aligned figures."""
    p = page(
        124,
        line(60, (37, "STATEMENT OF PROFIT OR LOSS")),
        line(100, (380, "Note")) + right(460.19, 100, "2024") + right(525.13, 100, "2023"),
        line(120, (37, "Revenue from contracts with customers - net"), (394, "28"))
        + right(473, 120, "1,234,567")
        + right(538, 120, "1,111,111"),
    )
    rows = parse_page_rows(p, 2024).rows
    assert rows[0].note == "28"
    assert rows[0].cells["current"].raw == "1,234,567"
    assert rows[0].label == "Revenue from contracts with customers - net"


def _w(text: str, x0: float, x1: float, top: float) -> Word:
    return Word(text, x0, top, x1, top + 9)


def _bestway_like_assets_page():
    """BWCL FY2025 p34, with POWER FY2025 p145's 'TOTAL ASSETS' printed as two touching runs."""
    t = 200.0
    ls = [
        line(60, (54, "STATEMENT OF FINANCIAL POSITION")),
        line(80, (54, "AS AT 30 JUNE 2025")),
        [_w("2025", 411, 432, 160), _w("2024", 499, 519, 160)],
        [_w("Note", 353, 372, 175), _w("(Rupees", 395, 427, 175), _w("'000)", 428, 447, 175)],
        line(t, (54, "Current assets")),
        [
            *line(t + 13, (54, "Stock in trade")),
            _w("23", 358, 367, t + 13),
            _w("7,113,113", 409, 449, t + 13),
            _w("5,647,036", 498, 538, t + 13),
        ],
        [
            *line(t + 26, (54, "Advance tax - net")),
            _w("6,116,579", 409, 449, t + 26),
            _w("4,106,063", 498, 538, t + 26),
        ],
        [
            *line(t + 39, (54, "Cash and bank balances")),
            _w("28", 358, 367, t + 39),
            _w("1,187,558", 409, 449, t + 39),
            _w("1,561,072", 498, 538, t + 39),
        ],
        [_w("14,417,250", 404, 449, t + 52), _w("11,314,171", 493, 538, t + 52)],
        [
            _w("TOTAL", 37, 69, t + 70),
            _w("ASSE", 72, 99, t + 70),
            _w("TS", 99, 112, t + 70),
            _w("20,000,000", 404, 449, t + 70),
            _w("19,000,000", 493, 538, t + 70),
        ],
    ]
    return page(34, *ls)


def test_cash_row_keeps_its_figure_and_note():
    rows = {r.label: r for r in parse_page_rows(_bestway_like_assets_page(), 2025).rows}
    cash = rows["Cash and bank balances"]
    assert cash.note == "28"
    assert cash.cells["current"].raw == "1,187,558"
    assert cash.cells["prior"].raw == "1,561,072"
    assert rows["Advance tax - net"].note is None
    assert "TOTAL ASSETS" in rows  # touching runs are glued, not spaced


def test_cash_and_total_assets_found_when_note_column_is_near_figures():
    pr = parse_page_rows(_bestway_like_assets_page(), 2025)
    res = apply_rules({BS: StatementRows(BS, 1000, [pr])}, 2025, 6)
    got = {(c.metric_code, c.column_role): c.raw_text for c in res.candidates}
    assert got[("cash", "current")] == "1,187,558"
    assert got[("total_assets", "current")] == "20,000,000"
    assert "cash" not in res.missing and "total_assets" not in res.missing


# --- Choosing the primary profit or loss statement (KOHC FY2024, PIOC FY2026) ---------------


def _section(
    t: StatementType, start: int, end: int, conf: float, heading: str = ""
) -> StatementSection:
    return StatementSection(t, Basis.UNCONSOLIDATED, start, end, 1, heading, conf)


PL, BSH, CF = StatementType.PROFIT_OR_LOSS, StatementType.BALANCE_SHEET, StatementType.CASH_FLOW


def test_profit_or_loss_after_balance_sheet_beats_a_notice_table():
    """KOHC FY2024: an AGM-notice table titled 'Profit and Loss Account' on page 14."""
    sections = [
        _section(PL, 14, 14, 0.9, "Sr. Requirements Information Profit and Loss Account"),
        _section(BSH, 58, 59, 1.0),
        _section(PL, 60, 61, 0.9),
        _section(CF, 63, 63, 1.0),
    ]
    primary = primary_sections(sections)
    assert primary[PL].page_start == 60
    assert primary[BSH].page_start == 58
    assert primary[CF].page_start == 63


def test_profit_or_loss_after_balance_sheet_beats_a_more_confident_note():
    """PIOC FY2026: the gratuity note quotes 'statement of profit or loss' at confidence 1.0."""
    sections = [
        _section(CF, 120, 120, 1.0, "STATEMENT OF CASH FLOWS DIRECT METHOD"),
        _section(BSH, 147, 148, 1.0),
        _section(PL, 149, 150, 0.9),
        _section(CF, 152, 152, 1.0),
        _section(PL, 174, 174, 1.0),
    ]
    primary = primary_sections(sections)
    assert primary[PL].page_start == 149
    assert primary[CF].page_start == 152


# --- Statement detection: nav strips, landscape spreads, row labels (CHCC FY2026) -----------

SPREAD_W, SPREAD_H = 1188, 846
NAV = line(
    21.3,
    (266, "Financial Statements Striving for Excellence Stakeholders Outlook"),
    (677, "IT Governance Business Model Financial Analysis Governance Sustainability & CSR Risk"),
)


def _spread(page_no: int):
    ls = [
        NAV,
        line(70.3, (54, "STATEMENT OF FINANCIAL POSITION"), (660, "STATEMENT OF PROFIT OR LOSS")),
        line(88.2, (54, "AS AT 30 JUNE 2026"), (660, "FOR THE YEAR ENDED 30 JUNE 2026")),
        line(114.7, (341, "Note"), (962, "Note"))
        + right(412, 114.7, "2026")
        + right(488, 114.7, "2025")
        + right(1033, 114.7, "2026")
        + right(1109, 114.7, "2025"),
        line(124.7, (406, "(Rupees in '000)"), (1027, "(Rupees in '000)")),
        line(134.6, (45, "ASSETS")),
    ]
    top = 163.4
    for i in range(14):
        ls.append(
            line(
                top,
                (65, f"Asset line {i}"),
                (348, str(i + 5)),
                (666, f"Income line {i}"),
                (966, str(i + 26)),
            )
            + right(430, top, f"{i + 1},111,111")
            + right(507, top, f"{i + 1},222,222")
            + right(1051, top, f"{i + 1},333,333")
            + right(1128, top, f"{i + 1},444,444")
        )
        top += 10.1
    return page(page_no, *ls, width=SPREAD_W, height=SPREAD_H)


def _nav_only(page_no: int):
    return page(
        page_no, NAV, line(400, (60, "Some narrative text")), width=SPREAD_W, height=SPREAD_H
    )


def test_two_statements_side_by_side_under_a_nav_strip():
    pages = [_nav_only(141), _nav_only(142), _spread(143)]
    primary = primary_sections(find_statements(pages, 2026), Basis.UNCONSOLIDATED)
    bs, pl = primary[BSH], primary[PL]
    assert (bs.page_start, pl.page_start) == (143, 143)
    assert bs.x_range is not None and pl.x_range is not None
    assert bs.x_range[1] <= SPREAD_W / 2 <= pl.x_range[0]
    assert bs.unit_scale == pl.unit_scale == 1000


def test_profit_or_loss_row_label_below_the_year_header_is_not_a_title():
    """CHCC FY2026 p144 / PIOC FY2024 p125: an OCI row label names the P&L statement."""
    ls = [
        line(70, (62, "STATEMENT OF COMPREHENSIVE INCOME")),
        line(117, (300, "Note")) + right(420, 117, "2026") + right(496, 117, "2025"),
        line(196, (54, "Items that will not be reclassified subsequently to")),
        line(207.7, (68, "statement of profit or loss")),
    ]
    ls += [
        line(230 + 11 * i, (54, f"Item {i}"))
        + right(441, 230 + 11 * i, f"({i + 1},555)")
        + right(518, 230 + 11 * i, f"({i + 1},666)")
        for i in range(8)
    ]
    assert classify_page(page(144, *ls), 2026) is None


# --- Label variants and arithmetic totals -----------------------------------------------------


@pytest.mark.parametrize("label", ["Sales-net", "Sales\u2013net", "Sales - net", "Turnover-net"])
def test_hyphenated_net_sales_labels(label):
    """KOHC FY2024/FY2025 print 'Sales\u2013net' and 'Sales-net' with no spaces."""
    row = Row(1, 1, 0, label, None, None, {}, None, 0)
    hits = {r.metric for r in RULES if r.matches(row)}
    assert hits == {"revenue"}, (normalise_label(label), hits)


def _subtotal(section: str, current: int, prior: int, line_no: int) -> Row:
    cells = {
        "current": Cell(str(current), Decimal(current), False, None),
        "prior": Cell(str(prior), Decimal(prior), False, None),
    }
    return Row(1, line_no, 0, "", None, section, cells, None, float(line_no))


def test_grand_total_with_a_nested_group_subtotal():
    """BWCL FY2026 p39: an unlabelled 'long term investments' subtotal nests inside the
    non-current subtotal, so the grand total is a run of the last two, not all three."""
    group = _subtotal("non_current_assets", 3_000, 2_500, 1)
    non_current = _subtotal("non_current_assets", 60_000, 55_000, 2)
    current = _subtotal("current_assets", 5_000, 4_000, 3)
    total = _subtotal("current_assets", 65_000, 59_000, 4)
    sides = frozenset({"non_current_assets", "current_assets"})
    assert grand_total([group, non_current, current, total], sides) is total


# --- Parser: tab glyphs are not garbled text (PIOC FY2024/FY2025) -----------------------------


def test_tab_glyph_chars_are_filtered_out():
    assert _not_tab_glyph({"object_type": "char", "text": TAB_GLYPH}) is False
    assert _not_tab_glyph({"object_type": "char", "text": "R"}) is True
    assert _not_tab_glyph({"object_type": "rect"}) is True


def test_tab_glyph_words_would_have_tripped_ocr():
    """Why the filter matters: one tab glyph between every token makes a page look garbled."""
    tokens = ["Revenue", "from", "contracts", "28", "1,234,567", "1,111,111"] * 20
    clean = [Word(t, 10.0 * i, 100, 10.0 * i + 8, 109) for i, t in enumerate(tokens)]
    with_tabs = [
        w for t in tokens for w in (Word(t, 0, 100, 8, 109), Word(TAB_GLYPH, 0, 100, 8, 109))
    ]
    assert needs_ocr(clean) is None
    assert needs_ocr(with_tabs) is not None
