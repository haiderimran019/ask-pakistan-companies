from decimal import Decimal

import pytest

from apc.extract.rules import Candidate
from apc.extract.service import extract_document
from tests.page_factory import statement_page
from tests.test_rules import BS_ROWS, PL_ROWS

pytestmark = pytest.mark.integration


def pages(pl_rows=PL_ROWS):
    return [
        statement_page(40, "STATEMENT OF FINANCIAL POSITION", BS_ROWS),
        statement_page(41, "STATEMENT OF PROFIT OR LOSS", pl_rows),
    ]


def facts(conn):
    return conn.execute(
        "SELECT metric_code, column_role, raw_text, normalized_value, status, page_no, "
        "extraction_method FROM ops.fact_candidate ORDER BY metric_code, column_role, line_no"
    ).fetchall()


def test_extract_stores_candidates_with_provenance(conn, store, kohc_doc):
    s = extract_document(kohc_doc, conn=conn, store=store, pages=pages())
    assert s.missing == []
    rows = facts(conn)
    rev = next(r for r in rows if r["metric_code"] == "revenue" and r["column_role"] == "current")
    assert rev["raw_text"] == "90,000"
    assert rev["normalized_value"] == Decimal("90000000")
    assert rev["page_no"] == 41
    lease = [r for r in rows if r["metric_code"] == "debt.lease_liabilities"]
    assert {r["status"] for r in lease} == {"needs_review"}
    status = conn.execute("SELECT status FROM ops.source_document").fetchone()["status"]
    assert status == "extracted"


def test_rerun_replaces_instead_of_duplicating(conn, store, kohc_doc):
    extract_document(kohc_doc, conn=conn, store=store, pages=pages())
    first = facts(conn)
    extract_document(kohc_doc, conn=conn, store=store, pages=pages())
    assert facts(conn) == first


def test_rerun_removes_rows_from_an_older_extractor_version(conn, store, kohc_doc):
    """Otherwise dbt would sum the old version's cells into the same fact."""
    extract_document(kohc_doc, conn=conn, store=store, pages=pages())
    n = len(facts(conn))
    conn.execute("UPDATE ops.fact_candidate SET extractor_version = 'rules-v0'")
    extract_document(kohc_doc, conn=conn, store=store, pages=pages())
    versions = conn.execute("SELECT DISTINCT extractor_version FROM ops.fact_candidate").fetchall()
    assert [v["extractor_version"] for v in versions] != ["rules-v0"]
    assert len(versions) == 1 and len(facts(conn)) == n


def test_missing_metric_quarantined_then_resolved_by_fallback(conn, store, kohc_doc):
    # Rename (not delete) the sales lines so the page still looks like a statement.
    no_sales = [
        (f"Item {i}", *r[1:]) if "sales" in r[0].lower() else r for i, r in enumerate(PL_ROWS)
    ]
    s = extract_document(kohc_doc, conn=conn, store=store, pages=pages(no_sales))
    assert s.missing == ["revenue"]
    q = conn.execute(
        "SELECT subject, reason_code FROM ops.quarantine WHERE resolved_at IS NULL"
    ).fetchall()
    assert q == [{"subject": f"{kohc_doc}#revenue", "reason_code": "metric_not_found"}]

    def fallback(missing, statements, fy, month, document_id):
        from apc.extract.fallback import FallbackResult
        from apc.extract.rules import BS, period_end

        return FallbackResult(
            [
                Candidate(
                    "revenue",
                    "current",
                    fy,
                    period_end(fy, month),
                    BS,
                    "Sales",
                    "1",
                    Decimal(1),
                    1000,
                    41,
                    (1, 2, 3, 4),
                    "llm:test",
                    0.7,
                )
            ]
        )

    s = extract_document(kohc_doc, conn=conn, store=store, pages=pages(no_sales), fallback=fallback)
    assert s.missing == []
    open_q = conn.execute(
        "SELECT count(*) AS n FROM ops.quarantine WHERE resolved_at IS NULL"
    ).fetchone()["n"]
    assert open_q == 0
