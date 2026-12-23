from datetime import UTC, date, datetime

import pytest

from apc.config import REPO_ROOT
from apc.manifest import (
    Company,
    ManifestError,
    ManifestRow,
    ManifestStatus,
    fiscal_period_end,
    load_companies,
    load_manifest,
    validate_manifest,
    write_manifest,
)

PIOC = Company(
    ticker="PIOC",
    legal_name="Pioneer Cement Limited",
    fy_end_month=6,
    website="pioneercement.com",
    psx_url="https://dps.psx.com.pk/company/PIOC",
    aliases="Pioneer Cement",
    extra_hosts="pioneer-rebrand.com.pk",
)
COMPANIES = {"PIOC": PIOC}


def row(**kw) -> ManifestRow:
    base = dict(
        ticker="PIOC",
        fiscal_year=2026,
        period_end=date(2026, 6, 30),
        source_url="https://pioneercement.com/cp_content/uploads/2026/annual-accounts-2026.pdf",
    )
    return ManifestRow(**{**base, **kw})


def test_fiscal_period_end_june_and_february_leap_year():
    assert fiscal_period_end(2026, 6) == date(2026, 6, 30)
    assert fiscal_period_end(2024, 2) == date(2024, 2, 29)


def test_aliases_are_split_on_pipes():
    c = PIOC.model_copy(update={})
    assert Company.model_validate({**c.model_dump(), "aliases": "A | B"}).aliases == ("A", "B")


@pytest.mark.parametrize(
    "url",
    [
        "https://dps.psx.com.pk/download/document/1.pdf",
        "https://financials.psx.com.pk/lib/DownloadPDF.php?id=1",
        "https://www.pioneercement.com/x.pdf",
        "https://assets.pioneercement.com/x.pdf",
        "https://pioneer-rebrand.com.pk/x.pdf",
    ],
)
def test_official_hosts_accepted(url):
    validate_manifest([row(source_url=url)], COMPANIES)


@pytest.mark.parametrize(
    "url",
    [
        "https://evilpioneercement.com/x.pdf",
        "https://scribd.com/x.pdf",
        "https://psx.com.pk.evil.io/x",
    ],
)
def test_unofficial_hosts_rejected(url):
    with pytest.raises(ManifestError, match="not an official source"):
        validate_manifest([row(source_url=url)], COMPANIES)


def test_wrong_period_end_rejected():
    with pytest.raises(ManifestError, match="period_end"):
        validate_manifest([row(period_end=date(2026, 12, 31))], COMPANIES)


def test_unknown_ticker_and_duplicates_reported_together():
    with pytest.raises(ManifestError) as e:
        validate_manifest([row(), row(), row(ticker="XYZ")], COMPANIES)
    text = str(e.value)
    assert "duplicate" in text and "unknown ticker XYZ" in text


def test_same_file_for_two_years_rejected():
    sha = "a" * 64
    with pytest.raises(ManifestError, match="same file"):
        validate_manifest(
            [row(sha256=sha), row(fiscal_year=2025, period_end=date(2025, 6, 30), sha256=sha)],
            COMPANIES,
        )


def test_ingested_row_requires_hash_and_date():
    with pytest.raises(ValueError, match="sha256 and downloaded_at"):
        row(status=ManifestStatus.INGESTED)


def test_non_http_url_rejected():
    with pytest.raises(ValueError, match="http"):
        row(source_url="file:///etc/passwd")


def test_write_then_load_round_trip(tmp_path):
    path = tmp_path / "manifest.csv"
    ingested = row(
        fiscal_year=2025,
        period_end=date(2025, 6, 30),
        status=ManifestStatus.INGESTED,
        sha256="b" * 64,
        byte_size=1234,
        downloaded_at=datetime(2026, 12, 23, 9, 0, tzinfo=UTC),
    )
    write_manifest(path, [row(), ingested])
    loaded = load_manifest(path)
    assert [r.key for r in loaded] == [
        ("PIOC", 2025, "annual_report"),
        ("PIOC", 2026, "annual_report"),
    ]
    assert loaded[0] == ingested
    assert [p.name for p in tmp_path.iterdir()] == ["manifest.csv"]  # no temp files left


def test_load_reports_bad_lines_with_line_numbers(tmp_path):
    path = tmp_path / "manifest.csv"
    write_manifest(path, [row()])
    path.write_text(path.read_text().replace("2026-06-30", "not-a-date"))
    with pytest.raises(ManifestError, match="line 2"):
        load_manifest(path)


def test_committed_data_files_are_valid():
    companies = load_companies(REPO_ROOT / "data" / "companies.csv")
    rows = load_manifest(REPO_ROOT / "data" / "manifest.csv")
    validate_manifest(rows, companies)
    assert len(companies) == 10
    years = {r.fiscal_year for r in rows}
    assert years == {2024, 2025, 2026}
    assert len(rows) == 30
