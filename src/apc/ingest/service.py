"""Admit annual reports to the manifest: download, check, and record the SHA-256.

`apc snapshot` reads only reports whose hash is in data/manifest.csv, so this is how a new
report gets in. A file is kept only if it came from the company's official host, its first
pages name the company and the fiscal year end, and no other manifest row already lists the
same bytes. Then the row is marked ingested with its sha256, size and time, and the PDF is
kept in data/cache (never committed) so the snapshot does not download it again.

A refused download marks the row blocked: a human gets the file and runs `apc add-file`.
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

from apc.ingest.http import (
    DownloadBlockedError,
    DownloadTimeoutError,
    NotAPdfError,
    PoliteClient,
    TooLargeError,
    TransientHTTPError,
)
from apc.ingest.identity import IdentityStatus, check_identity
from apc.manifest import AcquiredVia, Company, ManifestRow, ManifestStatus

log = logging.getLogger(__name__)


class Outcome(StrEnum):
    ADDED = "added"  # hash recorded; the snapshot can read this report now
    BLOCKED = "blocked"  # 401/403/robots: a human must supply the file
    FAILED = "failed"  # nothing recorded; `reason` says why


@dataclass(frozen=True)
class Result:
    row: ManifestRow
    outcome: Outcome
    reason: str = ""


def cache_path(cache_dir: Path, ticker: str, fiscal_year: int, sha256: str) -> Path:
    """Where a report's bytes are kept locally; `apc snapshot` reads the same path."""
    return cache_dir / f"{ticker}-{fiscal_year}-{sha256[:16]}.pdf"


def replace_row(row: ManifestRow, **changes: object) -> ManifestRow:
    return ManifestRow.model_validate({**row.model_dump(), **changes})


def admit(
    row: ManifestRow,
    company: Company,
    data: bytes,
    *,
    known: dict[str, tuple[str, int, str]],
    cache_dir: Path,
    skip_identity: bool = False,
    now: datetime | None = None,
) -> Result:
    """Check bytes for one row and, if they pass, record them. `known` maps the sha256 of
    every other manifest row to that row's key."""
    sha = hashlib.sha256(data).hexdigest()
    other = known.get(sha)
    if other is not None and other != row.key:
        return Result(row, Outcome.FAILED, f"same file already listed as {other}")
    try:  # always opened, so a corrupt file is refused even with skip_identity
        identity = check_identity(data, company, row.fiscal_year)
    except Exception as e:  # pdfium could not open it: corrupt or encrypted
        return Result(row, Outcome.FAILED, f"unreadable PDF: {type(e).__name__}: {e}")
    if identity.status != IdentityStatus.VERIFIED and not skip_identity:
        return Result(row, Outcome.FAILED, f"identity {identity.status}: {identity.detail}")
    path = cache_path(cache_dir, row.ticker, row.fiscal_year, sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    updated = replace_row(
        row,
        status=ManifestStatus.INGESTED,
        sha256=sha,
        byte_size=len(data),
        downloaded_at=(now or datetime.now(UTC)).replace(microsecond=0),
    )
    return Result(updated, Outcome.ADDED)


def fetch_row(
    row: ManifestRow,
    company: Company,
    client: PoliteClient,
    *,
    known: dict[str, tuple[str, int, str]],
    cache_dir: Path,
) -> Result:
    """Download one row politely and admit it. Never raises for an expected failure."""
    try:
        fetched = client.download_pdf(row.source_url)
    except DownloadBlockedError as e:
        return Result(replace_row(row, status=ManifestStatus.BLOCKED), Outcome.BLOCKED, str(e))
    except (NotAPdfError, TooLargeError, DownloadTimeoutError) as e:
        return Result(row, Outcome.FAILED, str(e))
    except (TransientHTTPError, httpx.HTTPError) as e:
        return Result(row, Outcome.FAILED, f"HTTP error: {e}")
    final_host = urlparse(fetched.final_url).netloc
    if not company.is_official_host(final_host):
        return Result(row, Outcome.FAILED, f"redirected to non-official host: {final_host}")
    return admit(row, company, fetched.content, known=known, cache_dir=cache_dir)


def add_file(
    row: ManifestRow,
    company: Company,
    path: Path,
    *,
    known: dict[str, tuple[str, int, str]],
    cache_dir: Path,
    skip_identity: bool = False,
) -> Result:
    """Record a PDF a human supplied after a blocked download. The file is not changed."""
    data = path.read_bytes()
    if not data.startswith(b"%PDF-"):
        return Result(row, Outcome.FAILED, f"{path} is not a PDF")
    row = replace_row(row, acquired_via=AcquiredVia.OWNER_PROVIDED)
    return admit(row, company, data, known=known, cache_dir=cache_dir, skip_identity=skip_identity)
