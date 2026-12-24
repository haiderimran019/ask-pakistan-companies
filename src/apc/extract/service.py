"""Extraction stage, run per document. Each step is idempotent per (document, version)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

import psycopg

from apc import db
from apc.extract.fallback import FallbackResult
from apc.extract.rows import parse_statement_rows
from apc.extract.rules import EXTRACTOR_VERSION, Candidate, StatementRows, apply_rules
from apc.extract.statements import (
    DETECTOR_VERSION,
    Basis,
    StatementSection,
    StatementType,
    find_statements,
    primary_sections,
)
from apc.parse.pdf import ParsedPage
from apc.parse.service import load_parsed
from apc.storage import ObjectStore

log = logging.getLogger(__name__)
STAGE = "extract"
REQUIRED = (StatementType.BALANCE_SHEET, StatementType.PROFIT_OR_LOSS)


def _document(conn: psycopg.Connection, document_id: str) -> dict:
    doc = conn.execute(
        """SELECT d.document_id, d.fiscal_year, d.parsed_object_key, d.company_id, c.ticker,
                  c.fy_end_month
             FROM ops.source_document d JOIN ops.company c USING (company_id)
            WHERE d.document_id = %s""",
        (document_id,),
    ).fetchone()
    if doc is None:
        raise LookupError(f"document {document_id} not found")
    if doc["parsed_object_key"] is None:
        raise LookupError(f"document {document_id} has not been parsed")
    return doc


def save_sections(
    conn: psycopg.Connection,
    document_id: str,
    sections: list[StatementSection],
    basis: Basis = Basis.UNCONSOLIDATED,
) -> dict[StatementType, StatementSection]:
    """Replace the document's sections; quarantine required statements that are missing.

    Must run inside a transaction. Returns the primary section per statement type.
    """
    primary = primary_sections(sections, basis)
    conn.execute("DELETE FROM ops.statement_section WHERE document_id = %s", (document_id,))
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO ops.statement_section (document_id, statement_type, basis, page_start,
                   page_end, unit_scale, heading, method, confidence, is_primary)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [
                (
                    document_id,
                    s.statement_type.value,
                    s.basis.value,
                    s.page_start,
                    s.page_end,
                    s.unit_scale,
                    s.heading[:500],
                    f"rule:{DETECTOR_VERSION}",
                    s.confidence,
                    primary.get(s.statement_type) is s,
                )
                for s in sections
            ],
        )
    for stype in REQUIRED:
        subject = f"{document_id}#{stype.value}"
        section = primary.get(stype)
        if section is None:
            others = [s.basis.value for s in sections if s.statement_type is stype]
            db.quarantine(
                conn,
                stage=STAGE,
                subject=subject,
                document_id=document_id,
                reason_code="statement_not_found",
                detail=f"no {basis.value} {stype.value} found"
                + (f" (found only: {', '.join(others)})" if others else ""),
            )
            continue
        db.resolve_quarantine(
            conn,
            stage=STAGE,
            subject=subject,
            resolution="statement found",
            reason_code="statement_not_found",
        )
        if section.unit_scale is None:
            db.quarantine(
                conn,
                stage=STAGE,
                subject=subject,
                document_id=document_id,
                reason_code="unit_scale_unknown",
                detail=f"no unit header on pages {section.page_start}-{section.page_end}",
            )
        else:
            db.resolve_quarantine(
                conn,
                stage=STAGE,
                subject=subject,
                resolution="unit found",
                reason_code="unit_scale_unknown",
            )
    return primary


def detect_sections(
    document_id: str,
    *,
    conn: psycopg.Connection,
    store: ObjectStore,
    pages: list[ParsedPage] | None = None,
) -> dict[StatementType, StatementSection]:
    doc = _document(conn, document_id)
    pages = pages if pages is not None else load_parsed(store, document_id)
    sections = find_statements(pages, doc["fiscal_year"])
    with conn.transaction():
        primary = save_sections(conn, document_id, sections)
    log.info(
        "%s FY%s: %d sections; primary %s",
        doc["ticker"],
        doc["fiscal_year"],
        len(sections),
        {k.value: f"p{v.page_start}-{v.page_end}" for k, v in primary.items()},
    )
    return primary


Fallback = Callable[..., FallbackResult]
"""(missing, statements, fiscal_year, fy_end_month, document_id) -> FallbackResult"""


@dataclass(frozen=True)
class ExtractSummary:
    document_id: str
    candidates: int
    by_method: dict[str, int]
    missing: list[str]
    needs_review: int


def _statement_rows(
    pages: list[ParsedPage], primary: dict[StatementType, StatementSection], fiscal_year: int
) -> dict[StatementType, StatementRows]:
    by_no = {p.page_no: p for p in pages}
    out = {}
    for stype, section in primary.items():
        if section.unit_scale is None:
            continue  # quarantined as unit_scale_unknown; no facts without a unit
        sp = [by_no[n] for n in section.pages if n in by_no]
        if section.x_range is not None:  # one of two statements printed side by side
            x0, x1 = section.x_range
            sp = [replace(p, words=[w for w in p.words if x0 <= w.x0 < x1]) for p in sp]
        out[stype] = StatementRows(stype, section.unit_scale, parse_statement_rows(sp, fiscal_year))
    return out


def save_candidates(
    conn: psycopg.Connection,
    doc: dict,
    candidates: list[Candidate],
    run_id: str,
    basis: Basis = Basis.UNCONSOLIDATED,
) -> int:
    """Replace all of this document's candidates (every extractor version, so an old
    version's rows can never be summed alongside the new ones). Review decisions are stored
    by printed cell, not by candidate, so they survive. Returns the number flagged
    needs_review. Must run inside a transaction."""
    conn.execute("DELETE FROM ops.fact_candidate WHERE document_id = %s", (doc["document_id"],))
    review = 0
    rows = []
    for c in candidates:
        status = "needs_review" if (c.notes or c.method == "absent_line") else "extracted"
        review += status == "needs_review"
        x0, top, x1, bottom = c.bbox if c.bbox else (None, None, None, None)
        rows.append(
            (
                doc["document_id"],
                doc["company_id"],
                c.metric_code,
                c.fiscal_year,
                c.period_end,
                c.column_role,
                basis.value,
                c.statement_type.value,
                c.raw_label,
                c.raw_text,
                c.value_as_printed,
                c.unit_scale,
                c.normalized_value,
                c.restated,
                c.page_no,
                c.line_no,
                x0,
                top,
                x1,
                bottom,
                c.method,
                EXTRACTOR_VERSION,
                round(c.confidence, 3),
                status,
                c.notes,
                run_id,
            )
        )
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO ops.fact_candidate (document_id, company_id, metric_code, fiscal_year,
                   period_end, column_role, basis, statement_type, raw_label, raw_text,
                   value_as_printed, unit_scale, normalized_value, restated_flag, page_no,
                   line_no, bbox_x0, bbox_top, bbox_x1, bbox_bottom, extraction_method,
                   extractor_version, confidence, status, notes, run_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                       %s, %s, %s, %s, %s, %s, %s, %s)""",
            rows,
        )
    return review


def extract_document(
    document_id: str,
    *,
    conn: psycopg.Connection,
    store: ObjectStore,
    fallback: Fallback | None = None,
    pages: list[ParsedPage] | None = None,
) -> ExtractSummary:
    doc = _document(conn, document_id)
    run_id = db.start_run(conn, STAGE, document_id=document_id)
    conn.commit()
    try:
        pages = pages if pages is not None else load_parsed(store, document_id)
        fy = doc["fiscal_year"]
        sections = find_statements(pages, fy)
        with conn.transaction():
            primary = save_sections(conn, document_id, sections)
            statements = _statement_rows(pages, primary, fy)
            result = apply_rules(statements, fy, doc["fy_end_month"])
            candidates, missing = result.candidates, result.missing
            reasons: dict[str, str] = {}
            if missing and fallback is not None and statements:
                fb = fallback(missing, statements, fy, doc["fy_end_month"], document_id)
                candidates = candidates + fb.candidates
                got = {c.metric_code for c in fb.candidates}
                missing = [m for m in missing if m not in got]
                reasons = fb.rejected
            review = save_candidates(conn, doc, candidates, run_id)
            current = {c.metric_code for c in candidates if c.column_role == "current"}
            for metric in sorted(current | set(missing)):
                subject = f"{document_id}#{metric}"
                if metric in missing:
                    db.quarantine(
                        conn,
                        stage=STAGE,
                        subject=subject,
                        document_id=document_id,
                        reason_code="metric_not_found",
                        detail=f"no rule found {metric}"
                        + (f"; fallback: {reasons[metric]}" if metric in reasons else ""),
                    )
                else:
                    db.resolve_quarantine(
                        conn,
                        stage=STAGE,
                        subject=subject,
                        resolution="extracted",
                        reason_code="metric_not_found",
                    )
            conn.execute(
                """UPDATE ops.source_document
                      SET status = CASE WHEN status IN ('registered', 'parsed') THEN 'extracted'
                                        ELSE status END, updated_at = now()
                    WHERE document_id = %s""",
                (document_id,),
            )
            by_method: dict[str, int] = {}
            for c in candidates:
                by_method[c.method] = by_method.get(c.method, 0) + 1
            summary = ExtractSummary(document_id, len(candidates), by_method, missing, review)
            db.finish_run(conn, run_id, "succeeded", detail=summary.__dict__)
        log.info("%s FY%s: %s", doc["ticker"], fy, summary)
        return summary
    except Exception as e:
        conn.rollback()
        db.quarantine(
            conn,
            stage=STAGE,
            subject=document_id,
            document_id=document_id,
            reason_code="extract_error",
            detail=f"{type(e).__name__}: {e}",
        )
        db.finish_run(conn, run_id, "failed", error=str(e))
        conn.commit()
        raise
