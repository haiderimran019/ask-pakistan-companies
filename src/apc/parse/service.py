"""Parse one registered document: words + boxes to the object store, page text to Postgres.

Idempotent per (document, parser version): re-running replaces that document's page rows in
one transaction and rewrites the same object key. Pages that needed OCR but got no text are
quarantined (reason `ocr_unavailable` or `ocr_failed`), never dropped silently.
"""

from __future__ import annotations

import gzip
import json
import logging
from dataclasses import dataclass

import psycopg

from apc import db
from apc.parse.pdf import PARSER_VERSION, OcrFn, ParsedPage, TextSource, parse_pdf
from apc.storage import ObjectStore

log = logging.getLogger(__name__)
STAGE = "parse"


@dataclass(frozen=True)
class ParseSummary:
    document_id: str
    pages: int
    native: int
    ocr: int
    missing: int
    object_key: str


def parsed_key(document_id: str, version: str = PARSER_VERSION) -> str:
    return f"parsed/{document_id}/{version}.json.gz"


def load_parsed(store: ObjectStore, document_id: str) -> list[ParsedPage]:
    raw = json.loads(gzip.decompress(store.get_bytes(parsed_key(document_id))))
    return [ParsedPage.from_dict(p) for p in raw["pages"]]


def parse_document(
    document_id: str, *, conn: psycopg.Connection, store: ObjectStore, ocr: OcrFn | None = None
) -> ParseSummary:
    doc = conn.execute(
        "SELECT object_key FROM ops.source_document WHERE document_id = %s", (document_id,)
    ).fetchone()
    if doc is None:
        raise LookupError(f"document {document_id} not found")
    run_id = db.start_run(conn, STAGE, document_id=document_id)
    conn.commit()
    try:
        data = store.get_bytes(doc["object_key"])
        pages = parse_pdf(data, ocr=ocr)
        key = parsed_key(document_id)
        payload = {
            "document_id": document_id,
            "parser_version": PARSER_VERSION,
            "pages": [p.to_dict() for p in pages],
        }
        store.put_overwrite(
            key, gzip.compress(json.dumps(payload).encode()), content_type="application/json"
        )
        with conn.transaction():
            conn.execute("DELETE FROM ops.page WHERE document_id = %s", (document_id,))
            with conn.cursor() as cur:
                cur.executemany(
                    """INSERT INTO ops.page (document_id, page_no, width_pt, height_pt, text,
                           text_source, word_count, ocr_reason, ocr_confidence, parser_version)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    [
                        (
                            document_id,
                            p.page_no,
                            p.width,
                            p.height,
                            p.text,
                            p.source.value,
                            len(p.words),
                            p.ocr_reason,
                            p.ocr_confidence,
                            PARSER_VERSION,
                        )
                        for p in pages
                    ],
                )
            missing = [p for p in pages if p.source == TextSource.NONE]
            for p in missing:
                reason = "ocr_failed" if "OCR failed" in (p.ocr_reason or "") else "ocr_unavailable"
                db.quarantine(
                    conn,
                    stage=STAGE,
                    subject=f"{document_id}#p{p.page_no}",
                    document_id=document_id,
                    reason_code=reason,
                    detail=p.ocr_reason or "",
                )
            # Pages that now have text close their earlier quarantine (e.g. a parser fix, or
            # OCR now available), and a successful parse closes an earlier parse error.
            conn.execute(
                """UPDATE ops.quarantine
                      SET resolved_at = now(), resolution = %s
                    WHERE stage = %s AND document_id = %s AND resolved_at IS NULL
                      AND (   (reason_code IN ('ocr_unavailable', 'ocr_failed')
                               AND NOT subject = ANY(%s))
                           OR (reason_code = 'parse_error' AND subject = %s))""",
                (
                    f"readable after re-parse ({PARSER_VERSION})",
                    STAGE,
                    document_id,
                    [f"{document_id}#p{p.page_no}" for p in missing],
                    document_id,
                ),
            )
            conn.execute(
                """UPDATE ops.source_document
                      SET status = CASE WHEN status = 'registered' THEN 'parsed' ELSE status END,
                          parsed_object_key = %s, parser_version = %s, updated_at = now()
                    WHERE document_id = %s""",
                (key, PARSER_VERSION, document_id),
            )
            summary = ParseSummary(
                document_id,
                len(pages),
                sum(p.source == TextSource.NATIVE for p in pages),
                sum(p.source == TextSource.OCR for p in pages),
                len(missing),
                key,
            )
            db.finish_run(conn, run_id, "succeeded", detail=summary.__dict__)
        return summary
    except Exception as e:
        conn.rollback()
        db.quarantine(
            conn,
            stage=STAGE,
            subject=document_id,
            document_id=document_id,
            reason_code="parse_error",
            detail=f"{type(e).__name__}: {e}",
        )
        db.finish_run(conn, run_id, "failed", error=str(e))
        conn.commit()
        raise
