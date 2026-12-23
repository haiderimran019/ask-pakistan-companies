"""Run validation over stored candidates and apply the outcome. Idempotent.

Statuses are recomputed from scratch on every run, from the candidate's own attributes plus
this run's results, so re-running never loses a review flag or keeps a stale one:

- any error, or rejected by a reviewer -> quarantined (with an ops.quarantine row)
- else approved by a reviewer -> validated
- else any warning,
  or flagged at extraction (notes, absent line, LLM pick) -> needs_review
- else                -> validated
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal

import psycopg
from psycopg.types.json import Jsonb

from apc import db
from apc.extract.rules import EXTRACTOR_VERSION
from apc.validate.checks import (
    VALIDATOR_VERSION,
    CheckResult,
    Fact,
    check_comparatives,
    check_document,
)

log = logging.getLogger(__name__)
STAGE = "validate"


@dataclass(frozen=True)
class ValidateSummary:
    candidates: int
    validated: int
    needs_review: int
    quarantined: int
    failures_by_check: dict[str, int]


def load_facts(conn: psycopg.Connection, tickers: list[str] | None = None) -> list[dict]:
    return conn.execute(
        """SELECT fc.candidate_id, fc.document_id::text AS document_id, fc.company_id,
                  fc.metric_code, fc.fiscal_year, d.fiscal_year AS report_year, fc.period_end,
                  fc.column_role, fc.basis, fc.normalized_value, fc.raw_text, fc.restated_flag,
                  fc.extraction_method, fc.status, fc.notes, fc.page_no, fc.line_no,
                  m.sign_rule, rd.decision AS review_decision, rd.note AS review_note
             FROM ops.fact_candidate fc
             LEFT JOIN ops.review_decision rd
               ON rd.document_id = fc.document_id AND rd.metric_code = fc.metric_code
              AND rd.column_role = fc.column_role AND rd.page_no = fc.page_no
              AND rd.line_no = fc.line_no AND rd.raw_text = fc.raw_text
             JOIN ops.source_document d ON d.document_id = fc.document_id
             JOIN ops.company c ON c.company_id = fc.company_id
             JOIN ops.metric m ON m.metric_code = fc.metric_code
            WHERE d.status <> 'superseded' AND fc.extractor_version = %(v)s
              AND (%(t)s::text[] IS NULL OR c.ticker = ANY(%(t)s))""",
        {"v": EXTRACTOR_VERSION, "t": tickers},
    ).fetchall()


def flagged_at_extraction(row: dict) -> bool:
    m = row["extraction_method"]
    return bool(row["notes"]) or m == "absent_line" or m.startswith("llm:")


def run_checks(rows: list[dict]) -> list[CheckResult]:
    facts = [
        Fact(
            r["candidate_id"],
            r["document_id"],
            r["company_id"],
            r["metric_code"],
            r["fiscal_year"],
            r["report_year"],
            r["period_end"],
            r["column_role"],
            r["basis"],
            Decimal(r["normalized_value"]),
            r["raw_text"],
            r["restated_flag"],
            r["extraction_method"],
            r["status"],
            r["sign_rule"],
        )
        for r in rows
    ]
    by_doc: dict[str, list[Fact]] = {}
    for f in facts:
        by_doc.setdefault(f.document_id, []).append(f)
    results = [r for doc_facts in by_doc.values() for r in check_document(doc_facts)]
    return results + check_comparatives(facts)


def validate(conn: psycopg.Connection, *, tickers: list[str] | None = None) -> ValidateSummary:
    run_id = db.start_run(conn, STAGE, subject=",".join(tickers) if tickers else "all")
    conn.commit()
    rows = load_facts(conn, tickers)
    results = run_checks(rows)
    by_candidate: dict[int, list[CheckResult]] = {}
    for r in results:
        by_candidate.setdefault(r.candidate_id, []).append(r)
    counts = {"validated": 0, "needs_review": 0, "quarantined": 0}
    failures: dict[str, int] = {}
    open_now: list[str] = []
    with conn.transaction():
        ids = [r["candidate_id"] for r in rows]
        conn.execute(
            "DELETE FROM ops.validation_result WHERE candidate_id = ANY(%s) "
            "AND validator_version = %s",
            (ids, VALIDATOR_VERSION),
        )
        with conn.cursor() as cur:
            cur.executemany(
                """INSERT INTO ops.validation_result
                       (candidate_id, check_name, validator_version, passed, severity, detail)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (candidate_id, check_name, validator_version) DO UPDATE
                      SET passed = ops.validation_result.passed AND EXCLUDED.passed,
                          severity = CASE WHEN EXCLUDED.severity = 'error'
                                            OR ops.validation_result.severity = 'error'
                                          THEN 'error'
                                          WHEN EXCLUDED.severity = 'warning'
                                            OR ops.validation_result.severity = 'warning'
                                          THEN 'warning' ELSE 'info' END,
                          detail = ops.validation_result.detail || EXCLUDED.detail""",
                [
                    (
                        r.candidate_id,
                        r.check_name,
                        VALIDATOR_VERSION,
                        r.passed,
                        r.severity,
                        Jsonb(r.detail),
                    )
                    for r in results
                ],
            )
        for row in rows:
            cid = row["candidate_id"]
            res = by_candidate.get(cid, [])
            errors = [r for r in res if not r.passed and r.severity == "error"]
            warnings = [r for r in res if not r.passed and r.severity == "warning"]
            decision = row["review_decision"]
            if errors or decision == "reject":
                status = "quarantined"
            elif decision == "approve":
                status = "validated"  # a human looked at the page; checks still passed
            elif warnings or flagged_at_extraction(row):
                status = "needs_review"
            else:
                status = "validated"
            counts[status] += 1
            for r in errors + warnings:
                failures[r.check_name] = failures.get(r.check_name, 0) + 1
            conn.execute(
                "UPDATE ops.fact_candidate SET status = %s WHERE candidate_id = %s",
                (status, cid),
            )
            # Keyed on the printed cell, not the candidate id, so a re-extract maps onto the
            # same quarantine row.
            subject = (
                f"{row['document_id']}#{row['metric_code']}#{row['column_role']}"
                f"#p{row['page_no']}l{row['line_no']}"
            )
            for r in errors:
                db.quarantine(
                    conn,
                    stage=STAGE,
                    subject=subject,
                    document_id=row["document_id"],
                    reason_code=f"validation_{r.check_name}",
                    detail=f"{row['metric_code']} {row['column_role']} "
                    f"(raw {row['raw_text']!r}): {r.detail}",
                )
                open_now.append(f"{subject}|validation_{r.check_name}")
            if decision == "reject" and not errors:
                db.quarantine(
                    conn,
                    stage=STAGE,
                    subject=subject,
                    document_id=row["document_id"],
                    reason_code="review_rejected",
                    detail=row["review_note"] or "",
                )
                open_now.append(f"{subject}|review_rejected")
        # Close validation failures in scope that no longer fail (fixed, or re-extracted).
        conn.execute(
            """UPDATE ops.quarantine SET resolved_at = now(), resolution = 'passes now'
                WHERE stage = %s AND resolved_at IS NULL AND document_id::text = ANY(%s)
                  AND NOT (subject || '|' || reason_code = ANY(%s))""",
            (STAGE, sorted({r["document_id"] for r in rows}), open_now),
        )
        summary = ValidateSummary(
            len(rows), counts["validated"], counts["needs_review"], counts["quarantined"], failures
        )
        db.finish_run(conn, run_id, "succeeded", detail=summary.__dict__)
    log.info("validate: %s", summary)
    return summary
