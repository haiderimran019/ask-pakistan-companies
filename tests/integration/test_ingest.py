"""End-to-end ingest against real Postgres and MinIO; only HTTP is faked."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from apc.ingest.http import HostRateLimiter, PoliteClient
from apc.ingest.service import Outcome, ingest_local_file, ingest_row, sync_companies
from apc.manifest import Company, ManifestRow, ManifestStatus
from tests.pdf_factory import FILLER, annual_report_pdf, make_pdf

pytestmark = pytest.mark.integration

URL = "https://pioneercement.com/cp_content/uploads/2026/annual-accounts-2026.pdf"
PIOC = Company(
    ticker="PIOC",
    legal_name="Pioneer Cement Limited",
    fy_end_month=6,
    website="pioneercement.com",
    psx_url="https://dps.psx.com.pk/company/PIOC",
    aliases="Pioneer Cement",
)
LUCK = Company(
    ticker="LUCK",
    legal_name="Lucky Cement Limited",
    fy_end_month=6,
    website="lucky-cement.com",
    psx_url="https://dps.psx.com.pk/company/LUCK",
    aliases="Lucky Cement",
)


class FakeSite:
    """Serves whatever bytes/status the test sets for each URL, and counts requests."""

    def __init__(self):
        self.responses: dict[str, httpx.Response] = {}
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.calls.append(url)
        if request.url.path == "/robots.txt":
            return httpx.Response(404)
        return self.responses.get(url, httpx.Response(404))

    def serve(self, url: str, content: bytes = b"", status: int = 200, **kw):
        self.responses[url] = httpx.Response(status, content=content, **kw)


@pytest.fixture
def site():
    return FakeSite()


@pytest.fixture
def client(site):
    limiter = HostRateLimiter(0.0)  # no waiting in tests
    with PoliteClient(
        "test/1.0", transport=httpx.MockTransport(site), limiter=limiter, max_attempts=1
    ) as c:
        yield c


@pytest.fixture
def setup(conn):
    sync_companies(conn, {"PIOC": PIOC, "LUCK": LUCK})
    conn.commit()
    return conn


def manifest_row(fy=2026, url=URL, ticker="PIOC") -> ManifestRow:
    return ManifestRow(ticker=ticker, fiscal_year=fy, period_end=date(fy, 6, 30), source_url=url)


def documents(conn):
    return conn.execute(
        "SELECT fiscal_year, sha256, status, supersedes_document_id, page_count "
        "FROM ops.source_document ORDER BY created_at"
    ).fetchall()


def open_quarantine(conn):
    return conn.execute(
        "SELECT subject, reason_code, seen_count FROM ops.quarantine WHERE resolved_at IS NULL"
    ).fetchall()


def test_first_ingest_registers_document_and_stores_original(setup, store, client, site):
    pdf = annual_report_pdf("Pioneer Cement Limited", 2026)
    site.serve(URL, pdf)
    result = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert result.outcome == Outcome.NEW
    assert result.row.status == ManifestStatus.INGESTED and result.row.sha256
    [doc] = documents(setup)
    assert doc["status"] == "registered" and doc["page_count"] == 2
    key = f"raw/PIOC/2026/{result.row.sha256}.pdf"
    assert store.get_bytes(key) == pdf


def test_rerun_is_idempotent_and_skips_download(setup, store, client, site):
    site.serve(URL, annual_report_pdf("Pioneer Cement Limited", 2026))
    first = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    n_calls = len(site.calls)
    again = ingest_row(first.row, PIOC, conn=setup, store=store, client=client)
    assert again.outcome == Outcome.SKIPPED
    assert len(site.calls) == n_calls  # nothing fetched
    assert len(documents(setup)) == 1


def test_refresh_with_same_bytes_is_unchanged(setup, store, client, site):
    site.serve(URL, annual_report_pdf("Pioneer Cement Limited", 2026))
    first = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    again = ingest_row(first.row, PIOC, conn=setup, store=store, client=client, refresh=True)
    assert again.outcome == Outcome.UNCHANGED
    assert again.document_id == first.document_id
    assert len(documents(setup)) == 1


def test_changed_file_creates_new_version_and_keeps_the_original(setup, store, client, site):
    v1 = annual_report_pdf("Pioneer Cement Limited", 2026)
    v2 = annual_report_pdf("Pioneer Cement Limited", 2026, extra="Revised: note 12 corrected")
    site.serve(URL, v1)
    first = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    site.serve(URL, v2)
    second = ingest_row(first.row, PIOC, conn=setup, store=store, client=client, refresh=True)
    assert second.outcome == Outcome.NEW_VERSION
    old, new = documents(setup)
    assert old["status"] == "superseded"
    assert str(new["supersedes_document_id"]) == first.document_id
    assert store.get_bytes(f"raw/PIOC/2026/{old['sha256']}.pdf") == v1  # original unchanged
    assert store.get_bytes(f"raw/PIOC/2026/{new['sha256']}.pdf") == v2


def test_blocked_download_is_quarantined_and_marked(setup, store, client, site):
    site.serve(URL, status=403)
    result = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert result.outcome == Outcome.BLOCKED
    assert result.row.status == ManifestStatus.BLOCKED
    assert open_quarantine(setup) == [
        {"subject": "PIOC/2026/annual_report", "reason_code": "download_blocked", "seen_count": 1}
    ]
    # Re-running bumps the same quarantine row instead of adding another.
    ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert [q["seen_count"] for q in open_quarantine(setup)] == [2]
    assert documents(setup) == []


def test_owner_provided_file_resolves_the_block(setup, store, client, site, tmp_path):
    site.serve(URL, status=403)
    blocked = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    path = tmp_path / "report.pdf"
    path.write_bytes(annual_report_pdf("Pioneer Cement Limited", 2026))
    result = ingest_local_file(blocked.row, PIOC, path, conn=setup, store=store)
    assert result.outcome == Outcome.NEW
    assert result.row.acquired_via.value == "owner_provided"
    assert open_quarantine(setup) == []


def test_wrong_document_is_kept_in_quarantine_but_not_registered(setup, store, client, site):
    site.serve(URL, annual_report_pdf("Lucky Cement Limited", 2026))  # wrong company
    result = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert result.outcome == Outcome.FAILED and result.reason == "identity_mismatch"
    assert documents(setup) == []
    keys = [o["Key"] for o in store._s3.list_objects_v2(Bucket=store.bucket).get("Contents", [])]
    assert len(keys) == 1 and keys[0].startswith("quarantine/PIOC/2026/")  # nothing in raw/


def test_newer_report_at_old_years_url_is_rejected(setup, store, client, site):
    url_2025 = URL.replace("2026", "2025")
    site.serve(url_2025, annual_report_pdf("Pioneer Cement Limited", 2026))
    result = ingest_row(
        manifest_row(fy=2025, url=url_2025), PIOC, conn=setup, store=store, client=client
    )
    assert result.reason == "identity_mismatch"


def test_html_error_page_is_quarantined_as_not_a_pdf(setup, store, client, site):
    site.serve(URL, b"<html>Maintenance</html>")
    result = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert result.reason == "not_a_pdf"
    assert [q["reason_code"] for q in open_quarantine(setup)] == ["not_a_pdf"]


def test_successful_retry_resolves_earlier_quarantine(setup, store, client, site):
    site.serve(URL, b"<html>Maintenance</html>")
    ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    site.serve(URL, annual_report_pdf("Pioneer Cement Limited", 2026))
    ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert open_quarantine(setup) == []
    resolved = setup.execute("SELECT resolution FROM ops.quarantine").fetchall()
    assert resolved == [{"resolution": "ingested"}]


def test_crash_after_upload_heals_on_rerun(setup, store, client, site, monkeypatch):
    site.serve(URL, annual_report_pdf("Pioneer Cement Limited", 2026))

    def boom(*a, **k):
        raise RuntimeError("simulated crash after upload")

    real_execute = setup.execute

    def execute(query, *args, **kwargs):
        if "INSERT INTO ops.source_document" in str(query):
            boom()
        return real_execute(query, *args, **kwargs)

    monkeypatch.setattr(setup, "execute", execute)
    with pytest.raises(RuntimeError):
        ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    setup.rollback()
    monkeypatch.undo()
    assert documents(setup) == []  # object uploaded, row missing
    result = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert result.outcome == Outcome.NEW  # upload was a no-op, row inserted
    assert len(documents(setup)) == 1


def test_same_file_listed_for_two_companies_is_rejected(setup, store, client, site):
    pdf = annual_report_pdf("Pioneer Cement Limited and Lucky Cement Limited", 2026)
    other = "https://lucky-cement.com/ar-2026.pdf"
    site.serve(URL, pdf)
    site.serve(other, pdf)
    ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    result = ingest_row(
        manifest_row(url=other, ticker="LUCK"), LUCK, conn=setup, store=store, client=client
    )
    assert result.reason == "duplicate_file"
    assert len(documents(setup)) == 1


def test_redirect_to_unofficial_host_is_rejected(setup, store, client, site):
    site.serve(URL, status=302, headers={"location": "https://mirror.example.com/a.pdf"})
    site.serve(
        "https://mirror.example.com/a.pdf", annual_report_pdf("Pioneer Cement Limited", 2026)
    )
    result = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert result.reason == "unofficial_redirect"
    assert documents(setup) == []


def test_recheck_registers_quarantined_bytes_without_downloading_again(setup, store, client, site):
    from apc.ingest.service import recheck_quarantined

    site.serve(URL, make_pdf([[], []]))  # scanned report: no text layer, no OCR available
    first = ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    assert first.reason == "identity_unverifiable"
    downloaded = setup.execute(
        "SELECT started_at FROM ops.pipeline_run ORDER BY started_at LIMIT 1"
    ).fetchone()["started_at"]
    hits = len(site.calls)

    def ocr(data, page):  # OCR becomes available later
        cover = "Pioneer Cement Limited annual report for the year ended June 30, 2026"
        return f"{cover} {' '.join(FILLER)}"

    result = recheck_quarantined(manifest_row(), PIOC, conn=setup, store=store, cover_ocr=ocr)
    assert result.outcome == Outcome.NEW
    assert len(site.calls) == hits  # no second download
    assert len(documents(setup)) == 1
    row = setup.execute(
        "SELECT downloaded_at, final_url, acquired_via FROM ops.source_document"
    ).fetchone()
    assert row["acquired_via"] == "download" and row["final_url"] == URL
    assert abs((row["downloaded_at"] - downloaded).total_seconds()) < 60
    assert open_quarantine(setup) == []


def test_recheck_ignores_bytes_from_another_url(setup, store, client, site):
    from apc.ingest.service import recheck_quarantined

    site.serve(URL, annual_report_pdf("Lucky Cement Limited", 2026))
    ingest_row(manifest_row(), PIOC, conn=setup, store=store, client=client)
    moved = manifest_row(url="https://pioneercement.com/cp_content/uploads/2026/new-ar.pdf")
    assert recheck_quarantined(moved, PIOC, conn=setup, store=store) is None


def test_recheck_with_nothing_kept_returns_none(setup, store):
    from apc.ingest.service import recheck_quarantined

    assert recheck_quarantined(manifest_row(), PIOC, conn=setup, store=store) is None
