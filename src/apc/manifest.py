"""Company seed and document manifest: load, validate, and write back.

The manifest (data/manifest.csv) is committed to git. It records, for every source PDF,
the company, fiscal year, official URL, SHA-256 and download date. PDFs themselves are
never committed.
"""

from __future__ import annotations

import calendar
import csv
import os
import tempfile
from collections.abc import Iterable
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

PSX_HOSTS = frozenset({"dps.psx.com.pk", "financials.psx.com.pk"})


class DocType(StrEnum):
    ANNUAL_REPORT = "annual_report"


class AcquiredVia(StrEnum):
    DOWNLOAD = "download"
    OWNER_PROVIDED = "owner_provided"  # a human supplied the file after a blocked download


class ManifestStatus(StrEnum):
    PENDING = "pending"
    INGESTED = "ingested"
    BLOCKED = "blocked"  # download refused (401/403/robots); a human must supply the file


class Company(BaseModel):
    model_config = ConfigDict(frozen=True)

    ticker: str = Field(pattern=r"^[A-Z]{2,8}$")
    legal_name: str = Field(min_length=3)
    fy_end_month: int = Field(ge=1, le=12)
    website: str
    psx_url: str
    aliases: tuple[str, ...] = Field(min_length=1)  # names to look for on the report cover
    extra_hosts: tuple[str, ...] = ()  # other official domains (e.g. after a rebrand)

    @field_validator("aliases", "extra_hosts", mode="before")
    @classmethod
    def _split_pipe(cls, v: object) -> object:
        if isinstance(v, str):
            return tuple(x.strip() for x in v.split("|") if x.strip())
        return v

    @property
    def website_host(self) -> str:
        return _bare_host(self.website)

    def is_official_host(self, host: str) -> bool:
        """PSX, the company's domain (or a subdomain of it), or a listed extra domain."""
        host = host.lower().removeprefix("www.")
        if host in PSX_HOSTS:
            return True
        for domain in (self.website_host, *(_bare_host(h) for h in self.extra_hosts)):
            if host == domain or host.endswith("." + domain):
                return True
        return False


class ManifestRow(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    ticker: str = Field(pattern=r"^[A-Z]{2,8}$")
    fiscal_year: int = Field(ge=2000, le=2100)
    period_end: date
    doc_type: DocType = DocType.ANNUAL_REPORT
    source_url: str
    source_label: str = ""
    acquired_via: AcquiredVia = AcquiredVia.DOWNLOAD
    status: ManifestStatus = ManifestStatus.PENDING
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    byte_size: int | None = Field(default=None, gt=0)
    downloaded_at: datetime | None = None
    notes: str = ""

    @field_validator("source_url")
    @classmethod
    def _url_is_http(cls, v: str) -> str:
        p = urlparse(v)
        if p.scheme not in {"http", "https"} or not p.netloc:
            raise ValueError(f"source_url must be an http(s) URL, got {v!r}")
        return v

    @field_validator("sha256", "downloaded_at", "byte_size", mode="before")
    @classmethod
    def _blank_is_none(cls, v: object) -> object:
        return None if v == "" else v

    @model_validator(mode="after")
    def _ingested_rows_have_hash(self) -> ManifestRow:
        if self.status == ManifestStatus.INGESTED and not (self.sha256 and self.downloaded_at):
            raise ValueError("ingested rows need sha256 and downloaded_at")
        return self

    @property
    def key(self) -> tuple[str, int, str]:
        return (self.ticker, self.fiscal_year, self.doc_type.value)

    @property
    def source_host(self) -> str:
        return _bare_host(self.source_url)


MANIFEST_COLUMNS = list(ManifestRow.model_fields)
COMPANY_COLUMNS = list(Company.model_fields)


class ManifestError(ValueError):
    """Raised with every problem found, so one run shows all of them."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("manifest invalid:\n  - " + "\n  - ".join(problems))


def _bare_host(url: str) -> str:
    host = urlparse(url if "://" in url else f"https://{url}").netloc.lower()
    return host.removeprefix("www.")


def fiscal_period_end(fiscal_year: int, fy_end_month: int) -> date:
    """FY2026 for a June year-end company ends on 2026-06-30."""
    last_day = calendar.monthrange(fiscal_year, fy_end_month)[1]
    return date(fiscal_year, fy_end_month, last_day)


def load_companies(path: Path) -> dict[str, Company]:
    with path.open(newline="", encoding="utf-8") as f:
        rows = [Company.model_validate(r) for r in csv.DictReader(f)]
    if not rows:
        raise ManifestError([f"{path} has no companies"])
    companies = {c.ticker: c for c in rows}
    if len(companies) != len(rows):
        raise ManifestError(["duplicate ticker in companies.csv"])
    return companies


def load_manifest(path: Path) -> list[ManifestRow]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        problems = []
        rows = []
        for i, raw in enumerate(reader, start=2):  # header is line 1
            try:
                rows.append(ManifestRow.model_validate(raw))
            except ValueError as e:
                problems.append(f"line {i}: {e}")
    if problems:
        raise ManifestError(problems)
    return rows


def validate_manifest(rows: Iterable[ManifestRow], companies: dict[str, Company]) -> None:
    """Cross-row and cross-file rules that a single row cannot check on its own."""
    problems: list[str] = []
    seen: dict[tuple[str, int, str], int] = {}
    hashes: dict[str, tuple[str, int, str]] = {}
    for n, row in enumerate(rows, start=2):
        company = companies.get(row.ticker)
        if company is None:
            problems.append(f"line {n}: unknown ticker {row.ticker}")
            continue
        if row.key in seen:
            problems.append(f"line {n}: duplicate {row.key} (first on line {seen[row.key]})")
        seen.setdefault(row.key, n)
        expected_end = fiscal_period_end(row.fiscal_year, company.fy_end_month)
        if row.period_end != expected_end:
            problems.append(
                f"line {n}: {row.ticker} FY{row.fiscal_year} period_end {row.period_end} "
                f"!= {expected_end}"
            )
        if not company.is_official_host(row.source_host):
            problems.append(
                f"line {n}: host {row.source_host!r} is not an official source for {row.ticker}"
            )
        if row.sha256:
            other = hashes.get(row.sha256)
            if other and other != row.key:
                problems.append(f"line {n}: same file (sha256) also listed as {other}")
            hashes[row.sha256] = row.key
    if problems:
        raise ManifestError(problems)


def write_manifest(path: Path, rows: Iterable[ManifestRow]) -> None:
    """Atomic write (temp file + rename) so a crash never leaves a half-written manifest."""
    ordered = sorted(rows, key=lambda r: r.key)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".manifest-", suffix=".csv")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=MANIFEST_COLUMNS, lineterminator="\n")
            writer.writeheader()
            for r in ordered:
                d = r.model_dump(mode="json")
                writer.writerow({k: "" if d[k] is None else d[k] for k in MANIFEST_COLUMNS})
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
