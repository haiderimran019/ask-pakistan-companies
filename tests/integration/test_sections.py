from datetime import date

import pytest

from apc import db
from apc.extract.service import detect_sections
from apc.extract.statements import StatementType
from apc.ingest.service import register_bytes, sync_companies
from apc.manifest import Company, ManifestRow
from tests.page_factory import statement_page
from tests.pdf_factory import annual_report_pdf

pytestmark = pytest.mark.integration

KOHC = Company(
    ticker="KOHC",
    legal_name="Kohat Cement Company Limited",
    fy_end_month=6,
    website="kohatcement.com",
    psx_url="https://dps.psx.com.pk/company/KOHC",
    aliases="Kohat Cement",
)
ROWS = [(f"Line item {i}", str(i), f"{i},234,567", f"{i},111,222") for i in range(1, 16)]


@pytest.fixture
def document_id(conn, store):
    sync_companies(conn, {"KOHC": KOHC})
    row = ManifestRow(
        ticker="KOHC",
        fiscal_year=2026,
        period_end=date(2026, 6, 30),
        source_url="https://www.kohatcement.com/ar.pdf",
    )
    run_id = db.start_run(conn, "ingest", subject="KOHC/2026/annual_report")
    doc = register_bytes(
        row,
        KOHC,
        annual_report_pdf("Kohat Cement Company Limited", 2026),
        conn=conn,
        store=store,
        run_id=run_id,
        final_url=None,
    ).document_id
    conn.execute(
        "UPDATE ops.source_document SET parsed_object_key = 'x' WHERE document_id = %s", (doc,)
    )
    conn.commit()
    return doc


def open_quarantine(conn):
    return conn.execute(
        "SELECT subject, reason_code FROM ops.quarantine WHERE stage = 'extract' "
        "AND resolved_at IS NULL ORDER BY subject"
    ).fetchall()


def test_sections_saved_and_missing_statement_quarantined(conn, store, document_id):
    pages = [
        statement_page(40, "STATEMENT OF FINANCIAL POSITION", ROWS),
        statement_page(90, "CONSOLIDATED STATEMENT OF PROFIT OR LOSS", ROWS),
    ]
    primary = detect_sections(document_id, conn=conn, store=store, pages=pages)
    assert set(primary) == {StatementType.BALANCE_SHEET}
    rows = conn.execute(
        "SELECT statement_type, basis, page_start, unit_scale, is_primary "
        "FROM ops.statement_section ORDER BY page_start"
    ).fetchall()
    assert rows == [
        {
            "statement_type": "balance_sheet",
            "basis": "unconsolidated",
            "page_start": 40,
            "unit_scale": 1000,
            "is_primary": True,
        },
        {
            "statement_type": "profit_or_loss",
            "basis": "consolidated",
            "page_start": 90,
            "unit_scale": 1000,
            "is_primary": False,
        },
    ]
    assert open_quarantine(conn) == [
        {"subject": f"{document_id}#profit_or_loss", "reason_code": "statement_not_found"}
    ]


def test_rerun_is_idempotent_and_resolves_quarantine(conn, store, document_id):
    bs = statement_page(40, "STATEMENT OF FINANCIAL POSITION", ROWS)
    detect_sections(document_id, conn=conn, store=store, pages=[bs])
    pl = statement_page(42, "STATEMENT OF PROFIT OR LOSS", ROWS)
    detect_sections(document_id, conn=conn, store=store, pages=[bs, pl])
    detect_sections(document_id, conn=conn, store=store, pages=[bs, pl])
    n = conn.execute("SELECT count(*) AS n FROM ops.statement_section").fetchone()["n"]
    assert n == 2
    assert open_quarantine(conn) == []


def test_missing_unit_header_is_quarantined(conn, store, document_id):
    pages = [
        statement_page(40, "STATEMENT OF FINANCIAL POSITION", ROWS, unit=""),
        statement_page(42, "STATEMENT OF PROFIT OR LOSS", ROWS),
    ]
    detect_sections(document_id, conn=conn, store=store, pages=pages)
    assert open_quarantine(conn) == [
        {"subject": f"{document_id}#balance_sheet", "reason_code": "unit_scale_unknown"}
    ]
