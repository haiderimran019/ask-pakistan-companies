from datetime import date

import pytest

from apc.ingest.service import register_bytes, sync_companies
from apc.manifest import Company, ManifestRow
from apc.parse.pdf import TextSource, Word
from apc.parse.service import load_parsed, parse_document
from tests.pdf_factory import FILLER, make_pdf

pytestmark = pytest.mark.integration

PIOC = Company(
    ticker="PIOC",
    legal_name="Pioneer Cement Limited",
    fy_end_month=6,
    website="pioneercement.com",
    psx_url="https://dps.psx.com.pk/company/PIOC",
    aliases="Pioneer Cement",
)


@pytest.fixture
def document_id(conn, store):
    sync_companies(conn, {"PIOC": PIOC})
    conn.commit()
    pdf = make_pdf(
        [
            ["Pioneer Cement Limited", "Annual Report 2026", *FILLER],
            [
                "Statement of financial position as at June 30, 2026",
                "Total assets 1,234,567",
                *FILLER,
            ],
            [],  # an image-only page
        ]
    )
    from apc import db

    row = ManifestRow(
        ticker="PIOC",
        fiscal_year=2026,
        period_end=date(2026, 6, 30),
        source_url="https://pioneercement.com/ar.pdf",
    )
    run_id = db.start_run(conn, "ingest", subject="PIOC/2026/annual_report")
    result = register_bytes(row, PIOC, pdf, conn=conn, store=store, run_id=run_id, final_url=None)
    return result.document_id


def pages(conn, document_id):
    return conn.execute(
        "SELECT page_no, text_source, word_count FROM ops.page WHERE document_id = %s "
        "ORDER BY page_no",
        (document_id,),
    ).fetchall()


def test_parse_writes_pages_and_words(conn, store, document_id):
    summary = parse_document(document_id, conn=conn, store=store)
    assert (summary.pages, summary.native, summary.ocr, summary.missing) == (3, 2, 0, 1)
    rows = pages(conn, document_id)
    assert [r["text_source"] for r in rows] == ["native", "native", "none"]
    status = conn.execute(
        "SELECT status FROM ops.source_document WHERE document_id = %s", (document_id,)
    ).fetchone()["status"]
    assert status == "parsed"
    parsed = load_parsed(store, document_id)
    total = next(w for w in parsed[1].words if w.text == "1,234,567")
    assert total.x0 > 0 and total.top > 0


def test_page_without_text_is_quarantined_not_dropped(conn, store, document_id):
    parse_document(document_id, conn=conn, store=store)
    q = conn.execute(
        "SELECT subject, reason_code FROM ops.quarantine WHERE stage = 'parse'"
    ).fetchall()
    assert q == [{"subject": f"{document_id}#p3", "reason_code": "ocr_unavailable"}]


def test_reparse_is_idempotent(conn, store, document_id):
    parse_document(document_id, conn=conn, store=store)
    parse_document(document_id, conn=conn, store=store)
    assert len(pages(conn, document_id)) == 3
    open_q = conn.execute(
        "SELECT seen_count FROM ops.quarantine WHERE stage = 'parse' AND resolved_at IS NULL"
    ).fetchall()
    assert open_q == [{"seen_count": 2}]


def test_ocr_fills_image_only_page(conn, store, document_id):
    def fake_ocr(data, index, w, h):
        return [Word("Scanned", 10, 10, 60, 22, conf=90.0)] * 30, 90.0

    summary = parse_document(document_id, conn=conn, store=store, ocr=fake_ocr)
    assert summary.ocr == 1 and summary.missing == 0
    assert pages(conn, document_id)[2]["text_source"] == TextSource.OCR.value


def test_reparse_that_reads_a_page_resolves_its_quarantine(conn, store, document_id):
    parse_document(document_id, conn=conn, store=store)  # page 3 has no text: quarantined

    def fake_ocr(data, index, w, h):
        return [Word("Scanned", 10, 10, 60, 22, conf=90.0)] * 30, 90.0

    parse_document(document_id, conn=conn, store=store, ocr=fake_ocr)
    q = conn.execute(
        "SELECT subject, resolved_at IS NOT NULL AS resolved, resolution FROM ops.quarantine "
        "WHERE stage = 'parse'"
    ).fetchall()
    assert len(q) == 1 and q[0]["subject"] == f"{document_id}#p3"
    assert q[0]["resolved"] and q[0]["resolution"].startswith("readable after re-parse")


def test_reparse_keeps_unreadable_page_open(conn, store, document_id):
    parse_document(document_id, conn=conn, store=store)
    parse_document(document_id, conn=conn, store=store)
    still_open = conn.execute(
        "SELECT count(*) AS n FROM ops.quarantine WHERE stage = 'parse' AND resolved_at IS NULL"
    ).fetchone()["n"]
    assert still_open == 1
