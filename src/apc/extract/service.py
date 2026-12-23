"""Extraction stage, run per document. Each step is idempotent per (document, version)."""

from __future__ import annotations

import logging

import psycopg

from apc import db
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
        """SELECT d.document_id, d.fiscal_year, d.parsed_object_key, c.ticker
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
