from decimal import Decimal

from apc.extract.rows import group_lines, parse_page_rows, parse_statement_rows
from tests.page_factory import line, page, right, statement_page


def test_group_lines_tolerates_small_baseline_shifts():
    words = line(100, (60, "Revenue")) + right(450, 101.5, "1,234") + line(130, (60, "Cost"))
    lines = group_lines(words)
    assert [[w.text for w in ln] for ln in lines] == [["Revenue", "1,234"], ["Cost"]]


def test_rows_assign_numbers_to_columns_by_position():
    p = statement_page(
        40,
        "STATEMENT OF PROFIT OR LOSS",
        [
            ("Revenue from contracts with customers - net", "24", "85,123,456", "79,000,001"),
            ("Cost of sales", "25", "(60,111,222)", "(58,333,444)"),
            ("Other income", "26", "-", "12,345"),
            ("Profit for the year", "", "9,876,543", ""),
        ],
    )
    pr = parse_page_rows(p, 2026)
    rows = {r.label: r for r in pr.rows}
    rev = rows["Revenue from contracts with customers - net"]
    assert rev.note == "24"
    assert rev.cells["current"].value == Decimal("85123456")
    assert rev.cells["prior"].value == Decimal("79000001")
    assert rows["Cost of sales"].cells["current"].value == Decimal("-60111222")
    assert rows["Other income"].cells["current"].is_dash
    assert set(rows["Profit for the year"].cells) == {"current"}
    assert rev.cells["current"].bbox[2] == 450  # right edge of the printed number


def test_restated_prior_column_is_flagged():
    p = statement_page(40, "STATEMENT OF FINANCIAL POSITION", [("Total assets", "", "1", "2")])
    p.words.extend(line(108, (515, "(Restated)")))
    pr = parse_page_rows(p, 2026)
    assert pr.panels[0].prior.restated is True
    assert pr.panels[0].current.restated is False


def test_sections_and_wrapped_labels():
    p = statement_page(
        40,
        "STATEMENT OF FINANCIAL POSITION",
        [
            ("NON-CURRENT LIABILITIES", "", "", ""),
            ("Long-term financing", "12", "10,000", "11,000"),
            ("Lease liabilities", "13", "500", "600"),
            ("CURRENT LIABILITIES", "", "", ""),
            ("Current portion of non-current", "", "", ""),
            ("liabilities", "12", "2,000", "1,500"),
            ("Short-term borrowings", "15", "3,000", "-"),
        ],
    )
    rows = parse_page_rows(p, 2026).rows
    got = [(r.section, r.label, r.cells["current"].raw) for r in rows]
    assert got == [
        ("non_current_liabilities", "Long-term financing", "10,000"),
        ("non_current_liabilities", "Lease liabilities", "500"),
        ("current_liabilities", "Current portion of non-current liabilities", "2,000"),
        ("current_liabilities", "Short-term borrowings", "3,000"),
    ]


def test_landscape_two_panel_balance_sheet():
    header = (
        line(100, (200, "Note"))
        + right(330, 100, "2026")
        + right(400, 100, "2025")
        + line(100, (620, "Note"))
        + right(750, 100, "2026")
        + right(820, 100, "2025")
    )
    body = [
        line(130, (40, "Long-term financing"), (200, "12"))
        + right(330, 130, "7,000")
        + right(400, 130, "8,000")
        + line(130, (440, "Cash and bank balances"), (620, "20"))
        + right(750, 130, "321")
        + right(820, 130, "123"),
    ]
    p = page(40, line(40, (40, "STATEMENT OF FINANCIAL POSITION")), header, *body, width=842)
    pr = parse_page_rows(p, 2026)
    assert len(pr.panels) == 2
    got = {
        (r.panel, r.label, r.note, r.cells["current"].raw, r.cells["prior"].raw) for r in pr.rows
    }
    assert got == {
        (0, "Long-term financing", "12", "7,000", "8,000"),
        (1, "Cash and bank balances", "20", "321", "123"),
    }


def test_continuation_page_reuses_layout():
    first = statement_page(40, "STATEMENT OF FINANCIAL POSITION", [("Total assets", "", "9", "8")])
    cont = page(
        41,
        line(130, (60, "Total equity and liabilities"))
        + right(450, 130, "9")
        + right(540, 130, "8"),
    )
    pages = parse_statement_rows([first, cont], 2026)
    assert pages[1].rows[0].cells["prior"].raw == "8"


def test_page_without_year_header_has_no_rows():
    p = page(3, line(100, (60, "Revenue")) + right(450, 100, "1,234"))
    assert parse_page_rows(p, 2026).rows == []
