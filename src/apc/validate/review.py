"""Human review of flagged candidates (absent lines, LLM picks, unusual changes).

A decision is stored against the printed cell and applied on the next `apc validate`.
"""

from __future__ import annotations

import psycopg


def flagged(conn: psycopg.Connection, tickers: list[str] | None = None) -> list[dict]:
    return conn.execute(
        """SELECT fc.candidate_id, c.ticker, fc.fiscal_year, fc.metric_code, fc.column_role,
                  fc.raw_label, fc.raw_text, fc.page_no, fc.extraction_method, fc.notes,
                  (SELECT string_agg(check_name || ':' || severity, ', ')
                     FROM ops.validation_result vr
                    WHERE vr.candidate_id = fc.candidate_id AND NOT vr.passed) AS failed_checks,
                  d.source_url
             FROM ops.fact_candidate fc
             JOIN ops.source_document d USING (document_id)
             JOIN ops.company c ON c.company_id = fc.company_id
            WHERE fc.status = 'needs_review' AND d.status <> 'superseded'
              AND (%s::text[] IS NULL OR c.ticker = ANY(%s))
            ORDER BY c.ticker, fc.fiscal_year, fc.metric_code, fc.column_role""",
        (tickers, tickers),
    ).fetchall()


def decide(
    conn: psycopg.Connection, candidate_id: int, decision: str, *, reviewer: str, note: str
) -> None:
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    if not note.strip():
        raise ValueError("a note is required: say what you checked on the page")
    cur = conn.execute(
        """INSERT INTO ops.review_decision (document_id, metric_code, column_role, page_no,
                  line_no, raw_text, decision, reviewer, note)
           SELECT document_id, metric_code, column_role, page_no, line_no, raw_text,
                  %s, %s, %s
             FROM ops.fact_candidate WHERE candidate_id = %s
           ON CONFLICT (document_id, metric_code, column_role, page_no, line_no) DO UPDATE
              SET raw_text = EXCLUDED.raw_text, decision = EXCLUDED.decision,
                  reviewer = EXCLUDED.reviewer, note = EXCLUDED.note, decided_at = now()""",
        (decision, reviewer, note.strip(), candidate_id),
    )
    if cur.rowcount == 0:
        raise LookupError(f"candidate {candidate_id} not found")
