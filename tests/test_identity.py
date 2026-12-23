import pytest

from apc.ingest.identity import IdentityStatus, check_identity, check_text
from apc.manifest import Company
from tests.pdf_factory import FILLER, annual_report_pdf, make_pdf


def company(ticker="DGKC", aliases="D.G. Khan Cement|DG Khan Cement") -> Company:
    return Company(
        ticker=ticker,
        legal_name="D.G. Khan Cement Company Limited",
        fy_end_month=6,
        website="dgcement.com",
        psx_url="https://dps.psx.com.pk/company/DGKC",
        aliases=aliases,
    )


PAD = " ".join(FILLER)


@pytest.mark.parametrize(
    "cover",
    [
        "D.G. KHAN CEMENT COMPANY LIMITED annual report for the year ended June 30, 2026",
        "D. G. Khan Cement Co. Ltd. Financial statements as at 30th June 2026",
        "DG Khan Cement - Annual Report 2025-26",
        "dg khan cement 2026 annual report",
    ],
)
def test_verified_cover_variants(cover):
    status, _ = check_text(f"{cover} {PAD}", company(), 2026)
    assert status == IdentityStatus.VERIFIED


def test_other_company_is_a_mismatch():
    status, detail = check_text(f"Lucky Cement annual report June 30, 2026 {PAD}", company(), 2026)
    assert status == IdentityStatus.MISMATCH
    assert "found" in detail


def test_newer_report_is_not_accepted_for_the_previous_year():
    # A FY2026 report shows June 30, 2025 as its comparative; it must not pass as FY2025.
    text = f"DG Khan Cement year ended June 30, 2026, comparative June 30, 2025 {PAD}"
    status, detail = check_text(text, company(), 2025)
    assert status == IdentityStatus.MISMATCH
    assert "later" in detail


@pytest.mark.parametrize(
    "outlook",
    [
        # Real case (BWCL FY2024): the AGM notice appoints auditors for the coming year.
        "appoint auditors and fix their remuneration for the year ending June 30, 2025",
        "the budget for FY2024-25 imposes higher taxes",
    ],
)
def test_forward_looking_dates_do_not_make_a_report_newer(outlook):
    text = f"DG Khan Cement Annual Report 2024 year ended June 30, 2024. {outlook} {PAD}"
    status, detail = check_text(text, company(), 2024)
    assert status == IdentityStatus.VERIFIED, detail


def test_missing_year_is_a_mismatch():
    status, _ = check_text(f"DG Khan Cement quarterly report March 31, 2026 {PAD}", company(), 2026)
    assert status == IdentityStatus.MISMATCH


def test_scanned_pdf_is_unverifiable():
    status, _ = check_text("   ", company(), 2026)
    assert status == IdentityStatus.UNVERIFIABLE


def test_check_identity_reads_real_pdf_bytes():
    c = company(ticker="PIOC", aliases="Pioneer Cement")
    good = annual_report_pdf("Pioneer Cement Limited", 2026)
    result = check_identity(good, c, 2026)
    assert result.status == IdentityStatus.VERIFIED
    assert result.page_count == 2
    assert check_identity(good, c, 2025).status == IdentityStatus.MISMATCH


def test_image_only_pdf_is_unverifiable():
    blank = make_pdf([[], []])
    assert check_identity(blank, company(), 2026).status == IdentityStatus.UNVERIFIABLE


def test_scanned_cover_is_verified_through_ocr_fallback():
    c = company(ticker="PIOC", aliases="Pioneer Cement")
    scanned = make_pdf([[], []])
    calls = []

    def fake_ocr(data, index):
        calls.append(index)
        return "PIONEER CEMENT LIMITED Annual Report for the year ended 30 June 2026 " + PAD

    result = check_identity(scanned, c, 2026, cover_ocr=fake_ocr)
    assert result.status == IdentityStatus.VERIFIED
    assert "via OCR" in result.detail and calls == [0, 1]


def test_ocr_fallback_not_used_when_text_layer_exists():
    c = company(ticker="PIOC", aliases="Pioneer Cement")

    def must_not_run(data, index):
        raise AssertionError("OCR should not run")

    pdf = annual_report_pdf("Pioneer Cement Limited", 2026)
    assert check_identity(pdf, c, 2026, cover_ocr=must_not_run).status == IdentityStatus.VERIFIED
