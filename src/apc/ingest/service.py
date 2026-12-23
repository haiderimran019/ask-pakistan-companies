"""Ingest: manifest row -> immutable object + ops.source_document row.

Idempotency:
- Object keys are content-addressed, so re-storing the same bytes is a no-op.
- `ops.source_document.sha256` is UNIQUE, so the same file is registered once.
- The object is written *before* the database row. If the process dies in between, the next
  run finds the object, skips the upload and inserts the row.

Change detection: if a (company, year, type) already has a current document and the newly
fetched bytes hash differently, a new document is inserted that supersedes the old one. The
old original is kept unchanged.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlparse

import httpx
import psycopg

from apc import db
from apc.ingest.http import (
    DownloadBlockedError,
    DownloadTimeoutError,
    NotAPdfError,
    PoliteClient,
    TooLargeError,
    TransientHTTPError,
)
from apc.ingest.identity import CoverOcr, IdentityStatus, check_identity
from apc.manifest import AcquiredVia, Company, ManifestRow, ManifestStatus
from apc.storage import ObjectStore, quarantine_pdf_key, raw_pdf_key

log = logging.getLogger(__name__)
STAGE = "ingest"


class Outcome(StrEnum):
    SKIPPED = "skipped"  # already ingested and not asked to refresh
    UNCHANGED = "unchanged"  # fetched again, same bytes
    NEW = "new"  # first document for this company/year/type
    NEW_VERSION = "new_version"  # bytes changed: new document supersedes the old one
    BLOCKED = "blocked"  # 401/403/robots: a human must provide the file
    FAILED = "failed"  # quarantined with a reason


@dataclass(frozen=True)
class IngestResult:
    row: ManifestRow
    outcome: Outcome
    document_id: str | None = None
    reason: str | None = None


def sync_companies(conn: psycopg.Connection, companies: dict[str, Company]) -> None:
    for c in companies.values():
        conn.execute(
            """INSERT INTO ops.company (ticker, legal_name, fy_end_month, website, psx_url)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (ticker) DO UPDATE
                  SET legal_name = EXCLUDED.legal_name, fy_end_month = EXCLUDED.fy_end_month,
                      website = EXCLUDED.website, psx_url = EXCLUDED.psx_url, updated_at = now()
                WHERE (ops.company.legal_name, ops.company.fy_end_month, ops.company.website,
                       ops.company.psx_url)
                   IS DISTINCT FROM (EXCLUDED.legal_name, EXCLUDED.fy_end_month,
                                     EXCLUDED.website, EXCLUDED.psx_url)""",
            (c.ticker, c.legal_name, c.fy_end_month, c.website, c.psx_url),
        )


def subject_of(row: ManifestRow) -> str:
    return f"{row.ticker}/{row.fiscal_year}/{row.doc_type.value}"


def ingest_row(
    row: ManifestRow,
    company: Company,
    *,
    conn: psycopg.Connection,
    store: ObjectStore,
    client: PoliteClient,
    refresh: bool = False,
    cover_ocr: CoverOcr | None = None,
) -> IngestResult:
    """Fetch one manifest row. Never raises for expected failures: they are quarantined."""
    subject = subject_of(row)
    if not refresh and row.status == ManifestStatus.INGESTED and row.sha256:
        doc = _document_by_sha(conn, row.sha256)
        if doc and store.exists(doc["object_key"]):
            return IngestResult(row, Outcome.SKIPPED, str(doc["document_id"]))

    run_id = db.start_run(conn, STAGE, subject=subject)
    conn.commit()
    try:
        fetched = client.download_pdf(row.source_url)
    except DownloadBlockedError as e:
        return _fail(conn, run_id, row, Outcome.BLOCKED, "download_blocked", str(e))
    except NotAPdfError as e:
        return _fail(conn, run_id, row, Outcome.FAILED, "not_a_pdf", str(e))
    except TooLargeError as e:
        return _fail(conn, run_id, row, Outcome.FAILED, "too_large", str(e))
    except DownloadTimeoutError as e:
        return _fail(conn, run_id, row, Outcome.FAILED, "download_timeout", str(e))
    except (TransientHTTPError, httpx.HTTPError) as e:
        return _fail(conn, run_id, row, Outcome.FAILED, "http_error", str(e))

    if not company.is_official_host(_host(fetched.final_url)):
        return _fail(
            conn,
            run_id,
            row,
            Outcome.FAILED,
            "unofficial_redirect",
            f"redirected to non-official host: {fetched.final_url}",
        )
    return register_bytes(
        row,
        company,
        fetched.content,
        conn=conn,
        store=store,
        run_id=run_id,
        final_url=fetched.final_url,
        cover_ocr=cover_ocr,
    )


def recheck_quarantined(
    row: ManifestRow,
    company: Company,
    *,
    conn: psycopg.Connection,
    store: ObjectStore,
    cover_ocr: CoverOcr | None = None,
) -> IngestResult | None:
    """Re-run the identity check on bytes already kept in quarantine for this row.

    Used after the identity check improves (or OCR becomes available), so a file that was
    downloaded once is not fetched again. Only bytes downloaded from this row's own source
    URL are considered. Returns None if there is nothing to re-check.
    """
    objects = sorted(
        store.list_keys(f"quarantine/{row.ticker}/{row.fiscal_year}/"),
        key=lambda o: o["LastModified"],
        reverse=True,
    )
    for obj in objects:
        meta = (store.head(obj["Key"]) or {}).get("Metadata", {})
        source = meta.get("source-url")
        if source and source != row.source_url:
            continue  # downloaded from a URL this row no longer points to
        if meta.get("acquired-via", "download") != row.acquired_via.value:
            continue
        downloaded_at = (
            datetime.fromisoformat(meta["downloaded-at"])
            if meta.get("downloaded-at")
            else obj["LastModified"]  # stored seconds after the download finished
        )
        run_id = db.start_run(conn, STAGE, subject=subject_of(row))
        conn.commit()
        log.info("%s: re-checking %s", subject_of(row), obj["Key"])
        return register_bytes(
            row,
            company,
            store.get_bytes(obj["Key"]),
            conn=conn,
            store=store,
            run_id=run_id,
            final_url=meta.get("final-url") or None,
            cover_ocr=cover_ocr,
            downloaded_at=downloaded_at,
        )
    return None


def ingest_local_file(
    row: ManifestRow,
    company: Company,
    path: Path,
    *,
    conn: psycopg.Connection,
    store: ObjectStore,
    skip_identity: bool = False,
    cover_ocr: CoverOcr | None = None,
) -> IngestResult:
    """Register a file a human supplied after a blocked download. Original stays unchanged."""
    data = path.read_bytes()
    if not data.startswith(b"%PDF-"):
        raise ValueError(f"{path} is not a PDF")
    row = replace_row(row, acquired_via=AcquiredVia.OWNER_PROVIDED)
    run_id = db.start_run(conn, STAGE, subject=subject_of(row))
    conn.commit()
    return register_bytes(
        row,
        company,
        data,
        conn=conn,
        store=store,
        run_id=run_id,
        final_url=None,
        skip_identity=skip_identity,
        cover_ocr=cover_ocr,
    )


def register_bytes(
    row: ManifestRow,
    company: Company,
    data: bytes,
    *,
    conn: psycopg.Connection,
    store: ObjectStore,
    run_id: str,
    final_url: str | None,
    skip_identity: bool = False,
    cover_ocr: CoverOcr | None = None,
    downloaded_at: datetime | None = None,
) -> IngestResult:
    sha = hashlib.sha256(data).hexdigest()
    subject = subject_of(row)
    now = downloaded_at or datetime.now(UTC)

    try:
        identity = check_identity(data, company, row.fiscal_year, cover_ocr=cover_ocr)
    except Exception as e:  # pdfium could not open it: corrupt or encrypted
        return _fail(
            conn, run_id, row, Outcome.FAILED, "unreadable_pdf", f"{type(e).__name__}: {e}"
        )
    if identity.status != IdentityStatus.VERIFIED and not skip_identity:
        reason = (
            "identity_mismatch"
            if identity.status == IdentityStatus.MISMATCH
            else "identity_unverifiable"
        )
        # Keep the bytes (write-once, outside raw/) so a human can inspect them without a
        # second download; nothing is registered.
        qkey = quarantine_pdf_key(row.ticker, row.fiscal_year, sha)
        # Provenance travels with the bytes, so a later re-check can register them honestly.
        store.put_immutable(
            qkey,
            data,
            content_type="application/pdf",
            metadata={
                "source-url": row.source_url,
                "final-url": final_url or "",
                "downloaded-at": now.isoformat(),
                "acquired-via": row.acquired_via.value,
            },
        )
        return _fail(
            conn, run_id, row, Outcome.FAILED, reason, f"{identity.detail}; kept at {qkey}"
        )

    existing = _document_by_sha(conn, sha)
    if existing is not None:
        if existing["subject"] != subject:
            # The same bytes are already registered under another company/year: almost
            # certainly a wrong URL in the manifest. Never attach one file to two facts.
            return _fail(
                conn,
                run_id,
                row,
                Outcome.FAILED,
                "duplicate_file",
                f"identical file already registered as {existing['subject']}",
            )
        db.finish_run(
            conn,
            run_id,
            "skipped",
            detail={"sha256": sha, "reason": "unchanged"},
            document_id=str(existing["document_id"]),
        )
        db.resolve_quarantine(conn, stage=STAGE, subject=subject, resolution="fetched again")
        conn.commit()
        updated = replace_row(
            row,
            status=ManifestStatus.INGESTED,
            sha256=sha,
            byte_size=len(data),
            downloaded_at=row.downloaded_at or existing["downloaded_at"],
        )
        return IngestResult(updated, Outcome.UNCHANGED, str(existing["document_id"]))

    key = raw_pdf_key(row.ticker, row.fiscal_year, sha)
    store.put_immutable(
        key,
        data,
        content_type="application/pdf",
        metadata={"ticker": row.ticker, "fiscal-year": str(row.fiscal_year)},
    )

    with conn.transaction():
        current = conn.execute(
            """SELECT d.document_id FROM ops.source_document d
                 JOIN ops.company c USING (company_id)
                WHERE c.ticker = %s AND d.fiscal_year = %s AND d.doc_type = %s
                  AND d.status <> 'superseded'
                FOR UPDATE""",
            (row.ticker, row.fiscal_year, row.doc_type.value),
        ).fetchone()
        supersedes = str(current["document_id"]) if current else None
        if supersedes:
            conn.execute(
                """UPDATE ops.source_document SET status = 'superseded', updated_at = now()
                    WHERE document_id = %s""",
                (supersedes,),
            )
        doc = conn.execute(
            """INSERT INTO ops.source_document
                   (company_id, fiscal_year, period_end, doc_type, source_url, final_url,
                    acquired_via, sha256, byte_size, page_count, object_key, downloaded_at,
                    supersedes_document_id)
               SELECT company_id, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                 FROM ops.company WHERE ticker = %s
               RETURNING document_id""",
            (
                row.fiscal_year,
                row.period_end,
                row.doc_type.value,
                row.source_url,
                final_url,
                row.acquired_via.value,
                sha,
                len(data),
                identity.page_count,
                key,
                now,
                supersedes,
                row.ticker,
            ),
        ).fetchone()
        if doc is None:
            raise LookupError(f"company {row.ticker} not in ops.company; run sync_companies")
        document_id = str(doc["document_id"])
        db.finish_run(
            conn,
            run_id,
            "succeeded",
            detail={
                "sha256": sha,
                "bytes": len(data),
                "pages": identity.page_count,
                "identity": identity.detail,
                "supersedes": supersedes,
            },
            document_id=document_id,
        )
        db.resolve_quarantine(conn, stage=STAGE, subject=subject, resolution="ingested")

    outcome = Outcome.NEW_VERSION if supersedes else Outcome.NEW
    updated = replace_row(
        row, status=ManifestStatus.INGESTED, sha256=sha, byte_size=len(data), downloaded_at=now
    )
    log.info("%s %s sha256=%s", subject, outcome.value, sha[:12])
    return IngestResult(updated, outcome, document_id)


def _host(url: str) -> str:
    return urlparse(url).netloc


def replace_row(row: ManifestRow, **changes: object) -> ManifestRow:
    return ManifestRow.model_validate({**row.model_dump(), **changes})


def _document_by_sha(conn: psycopg.Connection, sha: str) -> dict | None:
    return conn.execute(
        """SELECT d.document_id, d.object_key, d.downloaded_at,
                  c.ticker || '/' || d.fiscal_year || '/' || d.doc_type AS subject
             FROM ops.source_document d JOIN ops.company c USING (company_id)
            WHERE d.sha256 = %s""",
        (sha,),
    ).fetchone()


def _fail(
    conn: psycopg.Connection,
    run_id: str,
    row: ManifestRow,
    outcome: Outcome,
    reason_code: str,
    detail: str,
) -> IngestResult:
    conn.rollback()
    db.quarantine(
        conn, stage=STAGE, subject=subject_of(row), reason_code=reason_code, detail=detail
    )
    db.finish_run(conn, run_id, "failed", error=f"{reason_code}: {detail}")
    conn.commit()
    log.warning("%s %s: %s", subject_of(row), reason_code, detail)
    new_status = ManifestStatus.BLOCKED if outcome == Outcome.BLOCKED else row.status
    return IngestResult(replace_row(row, status=new_status), outcome, reason=reason_code)
