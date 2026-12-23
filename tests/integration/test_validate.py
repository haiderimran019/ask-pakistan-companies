import pytest

from apc.extract.service import extract_document
from apc.validate.service import validate
from tests.page_factory import statement_page
from tests.test_rules import BS_ROWS, PL_ROWS

pytestmark = pytest.mark.integration


def pages(unit):
    return [
        statement_page(40, "STATEMENT OF FINANCIAL POSITION", BS_ROWS, unit=unit),
        statement_page(41, "STATEMENT OF PROFIT OR LOSS", PL_ROWS, unit=unit),
    ]


def statuses(conn):
    rows = conn.execute(
        "SELECT metric_code, column_role, status FROM ops.fact_candidate"
    ).fetchall()
    out = {}
    for r in rows:
        out.setdefault((r["metric_code"], r["column_role"]), set()).add(r["status"])
    return out


def open_q(conn):
    return conn.execute(
        "SELECT subject, reason_code FROM ops.quarantine WHERE stage = 'validate' "
        "AND resolved_at IS NULL ORDER BY subject"
    ).fetchall()


def test_clean_statements_validate_and_flags_survive(conn, store, kohc_doc):
    extract_document(kohc_doc, conn=conn, store=store, pages=pages("(Rupees in million)"))
    s = validate(conn)
    st = statuses(conn)
    assert st[("revenue", "current")] == {"validated"}
    assert st[("cash", "prior")] == {"validated"}
    assert st[("debt.lease_liabilities", "current")] == {"needs_review"}  # absent line
    # No equity-and-liabilities total in this fixture: identity can't be checked -> review.
    assert st[("total_assets", "current")] == {"needs_review"}
    assert s.quarantined == 0 and open_q(conn) == []
    again = validate(conn)
    assert again == s and statuses(conn) == st


def test_unit_error_is_quarantined_then_resolved_when_fixed(conn, store, kohc_doc):
    # Same figures read as thousands: revenue 90,000 thousand = 90m PKR, implausibly small.
    extract_document(kohc_doc, conn=conn, store=store, pages=pages("(Rupees in '000)"))
    s = validate(conn)
    assert s.failures_by_check.get("unit_magnitude", 0) > 0
    assert statuses(conn)[("revenue", "current")] == {"quarantined"}
    reasons = {q["reason_code"] for q in open_q(conn)}
    assert "validation_unit_magnitude" in reasons

    extract_document(kohc_doc, conn=conn, store=store, pages=pages("(Rupees in million)"))
    validate(conn)
    assert open_q(conn) == []
    detail = conn.execute(
        "SELECT count(*) AS n FROM ops.validation_result WHERE NOT passed AND severity = 'error'"
    ).fetchone()["n"]
    assert detail == 0


def test_review_decisions_survive_reextraction(conn, store, kohc_doc):
    from apc.validate.review import decide, flagged

    extract_document(kohc_doc, conn=conn, store=store, pages=pages("(Rupees in million)"))
    validate(conn)
    lease = [r for r in flagged(conn) if r["metric_code"] == "debt.lease_liabilities"]
    assert len(lease) == 2
    decide(
        conn,
        lease[0]["candidate_id"],
        "approve",
        reviewer="t",
        note="checked page 40: no lease line",
    )
    decide(conn, lease[1]["candidate_id"], "reject", reviewer="t", note="wrong page")
    with pytest.raises(ValueError):
        decide(conn, lease[1]["candidate_id"], "approve", reviewer="t", note=" ")
    conn.commit()
    # Re-extract: new candidate ids, same printed cells -> decisions still apply.
    extract_document(kohc_doc, conn=conn, store=store, pages=pages("(Rupees in million)"))
    validate(conn)
    st = statuses(conn)
    roles = {lease[0]["column_role"]: "validated", lease[1]["column_role"]: "quarantined"}
    for role, want in roles.items():
        assert st[("debt.lease_liabilities", role)] == {want}
    assert [q["reason_code"] for q in open_q(conn)] == ["review_rejected"]
