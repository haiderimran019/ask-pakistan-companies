import hashlib
from datetime import UTC, date, datetime

from apc.ingest.http import DownloadBlockedError, Downloaded, NotAPdfError
from apc.ingest.service import Outcome, add_file, admit, cache_path, fetch_row
from apc.manifest import AcquiredVia, Company, ManifestRow, ManifestStatus
from apc.snapshot import load_pdf
from tests.pdf_factory import annual_report_pdf, make_pdf

COMPANY = Company(
    ticker="KOHC",
    legal_name="Kohat Cement Company Limited",
    fy_end_month=6,
    website="kohatcement.com",
    psx_url="https://dps.psx.com.pk/company/KOHC",
    aliases="Kohat Cement",
)
URL = "https://kohatcement.com/reports/ar-2026.pdf"
GOOD = annual_report_pdf("Kohat Cement Company Limited", 2026)
NOW = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)


def row(fy=2026, **kw) -> ManifestRow:
    return ManifestRow(
        ticker="KOHC", fiscal_year=fy, period_end=date(fy, 6, 30), source_url=URL, **kw
    )


class FakeClient:
    def __init__(self, result):
        self.result = result
        self.urls: list[str] = []

    def download_pdf(self, url):
        self.urls.append(url)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_admitted_report_records_hash_and_lands_where_the_snapshot_reads(tmp_path):
    r = admit(row(), COMPANY, GOOD, known={}, cache_dir=tmp_path, now=NOW)
    assert r.outcome == Outcome.ADDED
    sha = hashlib.sha256(GOOD).hexdigest()
    assert (r.row.status, r.row.sha256, r.row.byte_size) == (
        ManifestStatus.INGESTED,
        sha,
        len(GOOD),
    )
    assert r.row.downloaded_at == NOW.replace(microsecond=0)
    assert cache_path(tmp_path, "KOHC", 2026, sha).read_bytes() == GOOD

    def no_download(url):
        raise AssertionError("the snapshot must read the cached file")

    assert load_pdf(r.row, no_download, tmp_path) == GOOD


def test_wrong_year_is_not_recorded(tmp_path):
    r = admit(row(fy=2025), COMPANY, GOOD, known={}, cache_dir=tmp_path)
    assert r.outcome == Outcome.FAILED and "identity mismatch" in r.reason
    assert r.row.sha256 is None and not list(tmp_path.iterdir())


def test_same_file_listed_twice_is_refused(tmp_path):
    sha = hashlib.sha256(GOOD).hexdigest()
    r = admit(
        row(), COMPANY, GOOD, known={sha: ("KOHC", 2025, "annual_report")}, cache_dir=tmp_path
    )
    assert r.outcome == Outcome.FAILED and "already listed" in r.reason


def test_blocked_download_marks_the_row_blocked(tmp_path):
    client = FakeClient(DownloadBlockedError("403 Forbidden"))
    r = fetch_row(row(), COMPANY, client, known={}, cache_dir=tmp_path)
    assert r.outcome == Outcome.BLOCKED and r.row.status == ManifestStatus.BLOCKED


def test_failed_download_leaves_the_row_pending(tmp_path):
    r = fetch_row(
        row(), COMPANY, FakeClient(NotAPdfError("text/html")), known={}, cache_dir=tmp_path
    )
    assert r.outcome == Outcome.FAILED and r.row.status == ManifestStatus.PENDING


def test_redirect_to_unofficial_host_is_refused(tmp_path):
    client = FakeClient(Downloaded("https://mirror.example.net/ar.pdf", GOOD))
    r = fetch_row(row(), COMPANY, client, known={}, cache_dir=tmp_path)
    assert r.outcome == Outcome.FAILED and "non-official host" in r.reason


def test_fetched_report_is_admitted(tmp_path):
    client = FakeClient(Downloaded(URL, GOOD))
    r = fetch_row(row(), COMPANY, client, known={}, cache_dir=tmp_path)
    assert r.outcome == Outcome.ADDED and client.urls == [URL]


def test_human_supplied_file_is_marked_owner_provided(tmp_path):
    path = tmp_path / "supplied.pdf"
    path.write_bytes(GOOD)
    r = add_file(row(), COMPANY, path, known={}, cache_dir=tmp_path / "cache")
    assert r.outcome == Outcome.ADDED and r.row.acquired_via == AcquiredVia.OWNER_PROVIDED
    assert path.read_bytes() == GOOD


def test_scanned_file_needs_the_explicit_skip(tmp_path):
    path = tmp_path / "scan.pdf"
    path.write_bytes(make_pdf([[], []]))
    r = add_file(row(), COMPANY, path, known={}, cache_dir=tmp_path)
    assert r.outcome == Outcome.FAILED and "unverifiable" in r.reason
    r = add_file(row(), COMPANY, path, known={}, cache_dir=tmp_path, skip_identity=True)
    assert r.outcome == Outcome.ADDED


def test_non_pdf_file_is_refused(tmp_path):
    path = tmp_path / "page.html"
    path.write_bytes(b"<html>")
    r = add_file(row(), COMPANY, path, known={}, cache_dir=tmp_path)
    assert r.outcome == Outcome.FAILED and "not a PDF" in r.reason


def test_corrupt_file_is_refused_even_when_identity_is_skipped(tmp_path):
    path = tmp_path / "broken.pdf"
    path.write_bytes(b"%PDF-1.4 not really a pdf")
    r = add_file(row(), COMPANY, path, known={}, cache_dir=tmp_path, skip_identity=True)
    assert r.outcome == Outcome.FAILED and "unreadable PDF" in r.reason
