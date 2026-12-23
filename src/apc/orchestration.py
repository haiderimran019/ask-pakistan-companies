"""Stage entry points for the orchestrator. Airflow tasks call these; they hold no logic of
their own beyond selecting work, so everything here is testable without Airflow.

Each function opens its own connections (tasks run in separate processes), is idempotent,
and returns a small JSON-serialisable summary for the task log / XCom.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import asdict

from apc.config import REPO_ROOT, Settings, get_settings
from apc.db import connect
from apc.storage import ObjectStore

log = logging.getLogger(__name__)


def run_ingest(
    tickers: list[str] | None = None,
    fiscal_years: list[int] | None = None,
    *,
    refresh: bool = False,
    settings: Settings | None = None,
) -> dict:
    """Download/register manifest rows (sequential: politeness limits are per host)."""
    from apc.ingest.http import PoliteClient
    from apc.ingest.service import Outcome, ingest_row, recheck_quarantined, sync_companies
    from apc.manifest import (
        ManifestStatus,
        load_companies,
        load_manifest,
        validate_manifest,
        write_manifest,
    )

    s = settings or get_settings()
    companies = load_companies(s.companies_path)
    rows = load_manifest(s.manifest_path)
    errors = validate_manifest(rows, companies)
    if errors:
        raise ValueError(f"manifest invalid: {errors[:5]}")
    selected = [
        r
        for r in rows
        if (not tickers or r.ticker in tickers)
        and (not fiscal_years or r.fiscal_year in fiscal_years)
    ]
    store = ObjectStore.from_settings(s)
    store.ensure_bucket()
    cover_ocr = _cover_ocr()
    by_key = {r.key: r for r in rows}
    counts: dict[str, int] = {}
    blocked: list[str] = []
    with (
        connect(s) as conn,
        PoliteClient(
            s.http_user_agent,
            min_interval=s.http_min_interval_seconds,
            timeout=s.http_timeout_seconds,
            max_attempts=s.http_max_attempts,
            max_bytes=s.http_max_bytes,
            deadline_seconds=s.http_deadline_seconds,
        ) as client,
    ):
        sync_companies(conn, companies)
        conn.commit()
        for row in selected:
            result = None
            if row.status != ManifestStatus.INGESTED:
                result = recheck_quarantined(
                    row, companies[row.ticker], conn=conn, store=store, cover_ocr=cover_ocr
                )
            if result is None:
                result = ingest_row(
                    row,
                    companies[row.ticker],
                    conn=conn,
                    store=store,
                    client=client,
                    refresh=refresh,
                    cover_ocr=cover_ocr,
                )
            by_key[row.key] = result.row
            write_manifest(s.manifest_path, by_key.values())
            counts[result.outcome.value] = counts.get(result.outcome.value, 0) + 1
            if result.outcome == Outcome.BLOCKED:
                blocked.append(f"{row.ticker} FY{row.fiscal_year}: {row.source_url}")
    # A blocked download needs a human (spec: stop and ask). Failing the task makes that
    # visible in Airflow instead of silently continuing with missing reports.
    if blocked:
        raise RuntimeError(
            "downloads blocked; supply files with `apc ingest-file`: " + "; ".join(blocked)
        )
    return counts


def _cover_ocr():
    try:
        from apc.parse.ocr import tesseract_available, tesseract_cover_text
    except ImportError:  # pragma: no cover
        return None
    return tesseract_cover_text if tesseract_available() else None


def select_documents(
    tickers: list[str] | None = None,
    fiscal_years: list[int] | None = None,
    document_id: str | None = None,
    *,
    settings: Settings | None = None,
) -> list[str]:
    """Current documents to (re)process: one document, or a ticker/year selection."""
    with connect(settings or get_settings()) as conn:
        rows = conn.execute(
            """SELECT d.document_id::text AS document_id
                 FROM ops.source_document d JOIN ops.company c USING (company_id)
                WHERE d.status <> 'superseded'
                  AND (%(doc)s::text IS NULL OR d.document_id::text = %(doc)s)
                  AND (%(t)s::text[] IS NULL OR c.ticker = ANY(%(t)s))
                  AND (%(y)s::int[] IS NULL OR d.fiscal_year = ANY(%(y)s))
                ORDER BY c.ticker, d.fiscal_year""",
            {"doc": document_id or None, "t": tickers or None, "y": fiscal_years or None},
        ).fetchall()
    return [r["document_id"] for r in rows]


def run_parse(document_id: str, *, settings: Settings | None = None) -> dict:
    from apc.parse.ocr import tesseract_available, tesseract_ocr
    from apc.parse.service import parse_document

    s = settings or get_settings()
    with connect(s) as conn:
        summary = parse_document(
            document_id,
            conn=conn,
            store=ObjectStore.from_settings(s),
            ocr=tesseract_ocr if tesseract_available() else None,
        )
    return asdict(summary)


def run_extract(
    document_id: str, *, use_llm: bool = True, settings: Settings | None = None
) -> dict:
    from apc.extract.service import extract_document

    s = settings or get_settings()
    fallback, ledger = None, None
    if use_llm and s.llm_provider != "disabled":
        from apc.extract.fallback import make_llm_fallback
        from apc.llm.client import OpenAICompatibleClient, PostgresLedger

        ledger = PostgresLedger(s.psycopg_conninfo)
        fallback = make_llm_fallback(OpenAICompatibleClient.from_settings(s, ledger))
    try:
        with connect(s) as conn:
            summary = extract_document(
                document_id, conn=conn, store=ObjectStore.from_settings(s), fallback=fallback
            )
    finally:
        if ledger is not None:
            ledger.close()
    return asdict(summary)


def run_index(document_id: str, *, settings: Settings | None = None) -> dict:
    from apc.index.narrative import index_document
    from apc.llm.client import PostgresLedger
    from apc.llm.embeddings import EmbeddingClient

    s = settings or get_settings()
    ledger = PostgresLedger(s.psycopg_conninfo)
    try:
        with connect(s) as conn:
            summary = index_document(
                document_id,
                conn=conn,
                store=ObjectStore.from_settings(s),
                embedder=EmbeddingClient.from_settings(s, ledger),
            )
    finally:
        ledger.close()
    return asdict(summary)


def run_validate(tickers: list[str] | None = None, *, settings: Settings | None = None) -> dict:
    from apc.validate.service import validate

    with connect(settings or get_settings()) as conn:
        return asdict(validate(conn, tickers=tickers or None))


def run_dbt(command: str = "build") -> dict:
    """Run dbt from the repo's dbt project; credentials come from the environment."""
    dbt = shutil.which("dbt")
    if dbt is None:
        raise RuntimeError("dbt not found on PATH (install the dbt dependency group)")
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [
            dbt,
            command,
            "--project-dir",
            str(REPO_ROOT / "dbt"),
            "--profiles-dir",
            str(REPO_ROOT / "dbt"),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=1800,
    )
    tail = proc.stdout[-4000:]
    log.info("dbt %s output:\n%s", command, tail)
    if proc.returncode != 0:
        raise RuntimeError(f"dbt {command} failed (exit {proc.returncode}):\n{tail}")
    return {"returncode": proc.returncode}
