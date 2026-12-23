"""End-to-end on one real annual report (M2): ingest -> parse -> sections -> rules.

The PDF is not in git, so this runs only where the report has been ingested locally (it is
copied from the local store into the throwaway test bucket) and is skipped in CI.

No extracted value is hard-coded here: the gold values are labelled by a human, and this
test must not leak predictions. It checks the report against itself instead: the balance
sheet balances, both year columns are found by rules, and every box sits on its page.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from apc import db
from apc.config import Settings
from apc.extract.rows import parse_statement_rows
from apc.extract.rules import EQUITY_LIABILITY_SECTIONS, grand_total
from apc.extract.service import extract_document
from apc.extract.statements import StatementType
from apc.ingest.service import register_bytes, sync_companies
from apc.manifest import load_companies
from apc.parse.service import load_parsed, parse_document
from apc.storage import ObjectStore

pytestmark = pytest.mark.integration

TICKER, FY = "KOHC", 2026
HEADLINE = ("revenue", "profit_after_tax", "total_assets", "cash")


@pytest.fixture(scope="module")
def real_pdf() -> bytes:
    try:
        local = ObjectStore.from_settings(Settings())
        keys = [o["Key"] for o in local.list_keys(f"raw/{TICKER}/{FY}/")]
    except Exception as e:  # store not running
        pytest.skip(f"local store unavailable: {e}")
    if not keys:
        pytest.skip(f"{TICKER} FY{FY} not ingested locally; run `apc ingest --ticker {TICKER}`")
    return local.get_bytes(keys[0])


@pytest.fixture
def extracted(conn, store, real_pdf):
    companies = load_companies(Settings().companies_path)
    company = companies[TICKER]
    sync_companies(conn, companies)
    from apc.manifest import ManifestRow

    row = ManifestRow(
        ticker=TICKER,
        fiscal_year=FY,
        period_end=date(FY, 6, 30),
        source_url=f"https://{company.website}/report.pdf",
    )
    run_id = db.start_run(conn, "ingest", subject=f"{TICKER}/{FY}/annual_report")
    doc = register_bytes(
        row, company, real_pdf, conn=conn, store=store, run_id=run_id, final_url=None
    ).document_id
    assert doc, "identity check failed on the real report"
    parse_document(doc, conn=conn, store=store)
    summary = extract_document(doc, conn=conn, store=store)  # rules only, no LLM
    return doc, summary


def candidates(conn, doc):
    return conn.execute(
        "SELECT * FROM ops.fact_candidate WHERE document_id = %s", (doc,)
    ).fetchall()


def check_primary_statements_found_unconsolidated_with_units(conn, extracted):
    doc, _ = extracted
    rows = conn.execute(
        "SELECT statement_type, unit_scale FROM ops.statement_section "
        "WHERE document_id = %s AND is_primary AND basis = 'unconsolidated'",
        (doc,),
    ).fetchall()
    found = {r["statement_type"]: r["unit_scale"] for r in rows}
    assert {"balance_sheet", "profit_or_loss"} <= set(found)
    assert all(found[k] in (1, 1000, 1_000_000) for k in ("balance_sheet", "profit_or_loss"))


def check_every_headline_metric_found_by_rules_for_both_years(conn, extracted):
    doc, summary = extracted
    assert summary.missing == []
    got = {
        (c["metric_code"], c["column_role"])
        for c in candidates(conn, doc)
        if c["extraction_method"].startswith("rule:")
    }
    for m in HEADLINE:
        assert (m, "current") in got and (m, "prior") in got, m


def check_boxes_lie_on_their_pages(conn, store, extracted):
    doc, _ = extracted
    pages = {p.page_no: p for p in load_parsed(store, doc)}
    for c in candidates(conn, doc):
        if c["bbox_x0"] is None:
            continue
        p = pages[c["page_no"]]
        assert 0 <= c["bbox_x0"] < c["bbox_x1"] <= p.width
        assert 0 <= c["bbox_top"] < c["bbox_bottom"] <= p.height
        words = [
            w.text
            for w in p.words
            if abs(w.x1 - c["bbox_x1"]) < 0.5 and abs(w.top - c["bbox_top"]) < 0.5
        ]
        assert words, f"no word at the cited box for {c['metric_code']}"


def check_balance_sheet_balances_against_the_reports_own_total(conn, store, extracted):
    doc, _ = extracted
    section = conn.execute(
        "SELECT page_start, page_end FROM ops.statement_section WHERE document_id = %s "
        "AND is_primary AND statement_type = 'balance_sheet' AND basis = 'unconsolidated'",
        (doc,),
    ).fetchone()
    pages = [
        p
        for p in load_parsed(store, doc)
        if section["page_start"] <= p.page_no <= section["page_end"]
    ]
    rows = [r for pr in parse_statement_rows(pages, FY) for r in pr.rows]
    labelled = [r for r in rows if "total equity and liabilities" in r.label.lower()]
    # The other side's total: a labelled line, or the unlabelled grand total that equals the
    # sum of the equity and liability subtotals.
    total = labelled[0] if labelled else grand_total(rows, EQUITY_LIABILITY_SECTIONS)
    assert total is not None, "no equity-and-liabilities total found"
    ta = {
        c["column_role"]: c["value_as_printed"]
        for c in candidates(conn, doc)
        if c["metric_code"] == "total_assets"
    }
    for role in ("current", "prior"):
        assert ta[role] == total.cells[role].value, role
    assert all(v > Decimal(0) for v in ta.values())


def check_rerun_is_idempotent(conn, store, extracted):
    doc, _ = extracted
    before = sorted(
        (c["metric_code"], c["column_role"], c["line_no"], c["normalized_value"])
        for c in candidates(conn, doc)
    )
    extract_document(doc, conn=conn, store=store)
    after = sorted(
        (c["metric_code"], c["column_role"], c["line_no"], c["normalized_value"])
        for c in candidates(conn, doc)
    )
    assert before == after


def check_cash_flow_statement_detected(conn, extracted):
    doc, _ = extracted
    n = conn.execute(
        "SELECT count(*) AS n FROM ops.statement_section WHERE document_id = %s "
        "AND statement_type = %s",
        (doc, StatementType.CASH_FLOW.value),
    ).fetchone()["n"]
    assert n >= 1


def test_end_to_end_on_one_real_report(conn, store, extracted):
    # One test so the 200+ page PDF is parsed once.
    check_primary_statements_found_unconsolidated_with_units(conn, extracted)
    check_cash_flow_statement_detected(conn, extracted)
    check_every_headline_metric_found_by_rules_for_both_years(conn, extracted)
    check_boxes_lie_on_their_pages(conn, store, extracted)
    check_balance_sheet_balances_against_the_reports_own_total(conn, store, extracted)
    check_rerun_is_idempotent(conn, store, extracted)
