from datetime import date
from decimal import Decimal

import pytest

from apc.extract.rows import parse_statement_rows
from apc.extract.rules import RULES, StatementRows, apply_rules, normalise_label
from apc.extract.statements import StatementType
from tests.page_factory import statement_page

BS_ROWS = [
    ("NON-CURRENT ASSETS", "", "", ""),
    ("Property, plant and equipment", "5", "60,000", "55,000"),
    ("CURRENT ASSETS", "", "", ""),
    ("Stores, spares and loose tools", "8", "4,000", "3,900"),
    ("Short-term investments", "10", "2,500", "1,000"),
    ("Cash and bank balances", "11", "1,234", "987"),
    ("TOTAL ASSETS", "", "67,734", "60,887"),
    ("NON-CURRENT LIABILITIES", "", "", ""),
    ("Long-term financing", "14", "10,000", "12,000"),
    ("Loan from sponsor", "15", "1,000", "1,000"),
    ("Deferred government grant", "16", "300", "350"),
    ("Deferred taxation", "17", "5,000", "4,500"),
    ("CURRENT LIABILITIES", "", "", ""),
    ("Trade and other payables", "18", "7,000", "6,500"),
    ("Accrued mark-up", "19", "400", "380"),
    ("Short-term borrowings", "20", "3,000", "-"),
    ("Current portion of long-term financing", "14", "2,000", "1,800"),
]
PL_ROWS = [
    ("Gross sales", "", "120,000", "110,000"),
    ("Less: sales tax and excise duty", "", "(30,000)", "(28,000)"),
    ("Net sales", "24", "90,000", "82,000"),
    ("Cost of sales", "25", "(70,000)", "(65,000)"),
    ("Profit before taxation", "", "8,000", "6,000"),
    ("Taxation", "26", "(2,500)", "(1,900)"),
    ("Profit for the year", "", "5,500", "4,100"),
]


def statements(bs_rows=BS_ROWS, pl_rows=PL_ROWS):
    bs = statement_page(40, "STATEMENT OF FINANCIAL POSITION", bs_rows)
    pl = statement_page(41, "STATEMENT OF PROFIT OR LOSS", pl_rows)
    return {
        StatementType.BALANCE_SHEET: StatementRows(
            StatementType.BALANCE_SHEET, 1000, parse_statement_rows([bs], 2026)
        ),
        StatementType.PROFIT_OR_LOSS: StatementRows(
            StatementType.PROFIT_OR_LOSS, 1000, parse_statement_rows([pl], 2026)
        ),
    }


def by_key(result):
    out = {}
    for c in result.candidates:
        out.setdefault((c.metric_code, c.column_role), []).append(c)
    return out


def test_headline_metrics_and_scale():
    r = apply_rules(statements(), 2026, 6)
    c = by_key(r)
    assert r.missing == []
    rev = c[("revenue", "current")][0]
    assert (rev.raw_label, rev.raw_text, rev.method) == (
        "Net sales",
        "90,000",
        "rule:revenue.net_first",
    )
    assert rev.normalized_value == Decimal("90000000")
    assert rev.period_end == date(2026, 6, 30)
    assert c[("revenue", "prior")][0].period_end == date(2025, 6, 30)
    assert c[("profit_after_tax", "current")][0].raw_text == "5,500"
    assert c[("total_assets", "prior")][0].raw_text == "60,887"
    cash = c[("cash", "current")][0]
    assert (cash.raw_label, cash.raw_text) == ("Cash and bank balances", "1,234")


def test_debt_components_follow_adr_0004():
    c = by_key(apply_rules(statements(), 2026, 6))
    ltf = c[("debt.long_term_financing", "current")]
    assert [x.raw_label for x in ltf] == ["Long-term financing", "Loan from sponsor"]
    assert c[("debt.current_portion_ltf", "current")][0].raw_text == "2,000"
    stb_prior = c[("debt.short_term_borrowings", "prior")][0]
    assert stb_prior.value_as_printed == 0  # printed as a dash
    labels = {x.raw_label for v in c.values() for x in v}
    for excluded in (
        "Deferred government grant",
        "Deferred taxation",
        "Accrued mark-up",
        "Trade and other payables",
        "Short-term investments",
    ):
        assert excluded not in labels


def test_absent_debt_line_is_zero_with_method_absent_line():
    c = by_key(apply_rules(statements(), 2026, 6))
    lease = c[("debt.lease_liabilities", "current")]
    assert len(lease) == 1 and lease[0].method == "absent_line"
    assert lease[0].value_as_printed == 0 and lease[0].bbox is None


def test_missing_headline_goes_to_fallback_not_zero():
    pl = [r for r in PL_ROWS if "sales" not in r[0].lower()]
    r = apply_rules(statements(pl_rows=pl), 2026, 6)
    assert "revenue" in r.missing
    assert all(c.metric_code != "revenue" for c in r.candidates)


def test_missing_statement_means_everything_on_it_is_missing():
    s = statements()
    del s[StatementType.BALANCE_SHEET]
    r = apply_rules(s, 2026, 6)
    assert set(r.missing) >= {"total_assets", "cash", "debt.long_term_financing"}


@pytest.mark.parametrize(
    ("label", "metric"),
    [
        ("Revenue from contracts with customers - net", "revenue"),
        ("Sales - net", "revenue"),
        ("Turnover - net", "revenue"),
        ("Revenue", "revenue"),
        ("Profit / (loss) for the year", "profit_after_tax"),
        ("(Loss) / profit for the year", "profit_after_tax"),
        ("Net profit for the year", "profit_after_tax"),
        ("Profit after taxation", "profit_after_tax"),
        ("Cash and cash equivalents", "cash"),
        ("Cash and bank balances", "cash"),
        ("Long term finances", "debt.long_term_financing"),
        ("Term finance certificates", "debt.long_term_financing"),
        ("Current portion of non-current liabilities", "debt.current_portion_ltf"),
        ("Current maturity of long-term loans", "debt.current_portion_ltf"),
        ("Short term borrowings - secured", "debt.short_term_borrowings"),
        ("Running finance under mark-up arrangements", "debt.short_term_borrowings"),
        ("Lease liabilities", "debt.lease_liabilities"),
        ("Current portion of lease liabilities", "debt.lease_liabilities"),
    ],
)
def test_label_variants(label, metric):
    from apc.extract.rows import Row

    section = {"debt.long_term_financing": "non_current_liabilities", "cash": "current_assets"}.get(
        metric, "current_liabilities"
    )
    row = Row(1, 1, 0, label, None, section, {}, None, 0)
    hits = {r.metric for r in RULES if r.matches(row)}
    assert hits == {metric}, (normalise_label(label), hits)


@pytest.mark.parametrize(
    "label",
    [
        "Gross sales",
        "Cost of sales",
        "Profit before taxation",
        "Total comprehensive income for the year",
        "Accrued mark-up on long-term financing",
        "Deferred liabilities",
        "Right-of-use assets",
        "Short-term investments",
        "Long-term deposits",
    ],
)
def test_non_matches(label):
    from apc.extract.rows import Row

    for section in ("current_liabilities", "non_current_liabilities", "current_assets"):
        row = Row(1, 1, 0, label, None, section, {}, None, 0)
        assert not [r.rule_id for r in RULES if r.matches(row)], (label, section)


UNLABELLED_TOTALS = [
    ("ASSETS", "", "", ""),
    ("Non current assets", "", "", ""),
    ("Property, plant and equipment", "14", "60,000", "55,000"),
    ("Long term deposits", "17", "1,000", "900"),
    ("", "", "61,000", "55,900"),
    ("Current assets", "", "", ""),
    ("Stock-in-trade", "21", "4,000", "3,000"),
    ("Cash and bank balances", "25", "1,234", "987"),
    ("", "", "5,234", "3,987"),
    ("", "", "66,234", "59,887"),
]


def test_unlabelled_grand_total_is_total_assets_when_the_sum_checks():
    bs = [r for r in BS_ROWS if r[0] != "TOTAL ASSETS"][7:] + UNLABELLED_TOTALS
    r = apply_rules(statements(bs_rows=bs), 2026, 6)
    ta = {c.column_role: c for c in r.candidates if c.metric_code == "total_assets"}
    assert ta["current"].raw_text == "66,234" and ta["prior"].raw_text == "59,887"
    assert ta["current"].method == "rule:total_assets.grand_total"
    assert "total_assets" not in r.missing


def test_unlabelled_row_that_does_not_add_up_is_not_total_assets():
    rows = [*UNLABELLED_TOTALS[:-1], ("", "", "66,235", "59,887")]  # off by one
    bs = [r for r in BS_ROWS if r[0] != "TOTAL ASSETS"][7:] + rows
    r = apply_rules(statements(bs_rows=bs), 2026, 6)
    assert "total_assets" in r.missing
