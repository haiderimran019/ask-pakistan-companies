from apc.extract.statements import (
    Basis,
    StatementType,
    classify_page,
    find_statements,
    primary_sections,
)
from tests.page_factory import line, page, statement_page

ROWS = [(f"Line item {i}", str(i), f"{i},234,567", f"{i},111,222") for i in range(1, 16)]


def test_unconsolidated_balance_sheet_detected_with_unit():
    p = statement_page(40, "UNCONSOLIDATED STATEMENT OF FINANCIAL POSITION", ROWS)
    sp = classify_page(p, 2026)
    assert sp.statement_type is StatementType.BALANCE_SHEET
    assert sp.basis is Basis.UNCONSOLIDATED
    assert sp.unit_scale == 1000
    assert sp.confidence >= 0.9


def test_consolidated_is_tagged_consolidated():
    p = statement_page(90, "CONSOLIDATED STATEMENT OF PROFIT OR LOSS", ROWS)
    sp = classify_page(p, 2026)
    assert sp.statement_type is StatementType.PROFIT_OR_LOSS
    assert sp.basis is Basis.CONSOLIDATED


def test_no_qualifier_means_standalone():
    p = statement_page(41, "STATEMENT OF CASH FLOWS", ROWS)
    assert classify_page(p, 2026).basis is Basis.UNCONSOLIDATED


def test_analysis_and_summary_pages_are_not_statements():
    for title in [
        "HORIZONTAL ANALYSIS - STATEMENT OF FINANCIAL POSITION",
        "SIX YEARS SUMMARY OF STATEMENT OF PROFIT OR LOSS",
        "CONDENSED INTERIM STATEMENT OF FINANCIAL POSITION",
        "NOTES TO THE UNCONSOLIDATED FINANCIAL STATEMENTS",
    ]:
        assert classify_page(statement_page(5, title, ROWS), 2026) is None, title


def test_title_in_body_text_is_ignored():
    body = [line(400 + 12 * i, (60, "the statement of financial position shows")) for i in range(5)]
    p = page(7, line(40, (60, "DIRECTORS' REPORT")), *body)
    assert classify_page(p, 2026) is None


def test_contents_page_without_numbers_is_ignored():
    p = page(
        2,
        line(50, (60, "Unconsolidated Statement of Financial Position")),
        line(64, (60, "Unconsolidated Statement of Profit or Loss")),
    )
    assert classify_page(p, 2026) is None


def test_consecutive_pages_merge_and_both_bases_are_kept():
    pages = [
        statement_page(40, "UNCONSOLIDATED STATEMENT OF FINANCIAL POSITION", ROWS),
        statement_page(41, "UNCONSOLIDATED STATEMENT OF FINANCIAL POSITION", ROWS),
        statement_page(42, "UNCONSOLIDATED STATEMENT OF PROFIT OR LOSS", ROWS),
        statement_page(90, "CONSOLIDATED STATEMENT OF FINANCIAL POSITION", ROWS),
    ]
    sections = find_statements(pages, 2026)
    bs = [s for s in sections if s.statement_type is StatementType.BALANCE_SHEET]
    assert [(s.basis, s.page_start, s.page_end) for s in bs] == [
        (Basis.UNCONSOLIDATED, 40, 41),
        (Basis.CONSOLIDATED, 90, 90),
    ]
    primary = primary_sections(sections)
    assert primary[StatementType.BALANCE_SHEET].pages == range(40, 42)
    assert StatementType.CASH_FLOW not in primary


def test_untitled_equity_and_liabilities_page_continues_balance_sheet():
    first = statement_page(40, "STATEMENT OF FINANCIAL POSITION", ROWS)
    cont_rows = [("EQUITY AND LIABILITIES", "", "", ""), *ROWS]
    cont = statement_page(41, "", cont_rows)
    sections = find_statements([first, cont], 2026)
    assert (sections[0].page_start, sections[0].page_end) == (40, 41)
