"""The dashboard snapshot: hash-checked downloads, and facts grouped as dbt groups them."""

import hashlib
from datetime import date, datetime
from decimal import Decimal

import pytest

from apc.extract.rules import Candidate
from apc.extract.statements import StatementType
from apc.manifest import Company, ManifestRow, ManifestStatus
from apc.snapshot import DEBT_COMPONENTS, Report, build_facts, load_pdf, validate

BS, PL = StatementType.BALANCE_SHEET, StatementType.PROFIT_OR_LOSS
PDF = b"%PDF-1.7 example"
SHA = hashlib.sha256(PDF).hexdigest()
COMPANY = Company(
    ticker="EXA",
    legal_name="Example Cement Limited",
    fy_end_month=6,
    website="example.com",
    psx_url="https://dps.psx.com.pk/company/EXA",
    aliases=("Example Cement",),
)


def row(fy: int, sha: str | None = SHA) -> ManifestRow:
    return ManifestRow(
        ticker="EXA",
        fiscal_year=fy,
        period_end=date(fy, 6, 30),
        source_url=f"https://example.com/ar-{fy}.pdf",
        status=ManifestStatus.INGESTED if sha else ManifestStatus.PENDING,
        sha256=sha,
        downloaded_at=datetime(2026, 12, 23) if sha else None,
    )


def cand(metric, value, fy, role="current", page=40, line=1, notes=None, restated=False):
    st = PL if metric in ("revenue", "profit_after_tax") else BS
    return Candidate(
        metric_code=metric,
        column_role=role,
        fiscal_year=fy,
        period_end=date(fy, 6, 30),
        statement_type=st,
        raw_label=metric,
        raw_text=f"{value:,}",
        value_as_printed=Decimal(value),
        unit_scale=1_000_000,  # Rs in million
        page_no=page,
        bbox=(10.0, 20.0, 60.0, 30.0),
        method="rule:test",
        confidence=0.95,
        restated=restated,
        notes=notes or [],
        line_no=line,
    )


def balanced(fy: int, role="current", cash=1_234, notes=None, restated=False):
    """A report's candidates that pass every check (assets = equity + liabilities)."""
    debt = [
        cand(m, 100 * (i + 1), fy, role, line=10 + i, restated=restated)
        for i, m in enumerate(DEBT_COMPONENTS)
    ]
    return [
        cand("total_assets", 67_734, fy, role, line=1, restated=restated),
        cand("check.total_equity_and_liabilities", 67_734, fy, role, line=2, restated=restated),
        cand("cash", cash, fy, role, line=3, notes=notes, restated=restated),
        cand("revenue", 90_000, fy, role, page=41, line=1, restated=restated),
        cand("profit_after_tax", -5_500, fy, role, page=41, line=2, restated=restated),
        *debt,
    ]


def report(fy: int, candidates: list[Candidate]) -> Report:
    rep = Report(row(fy), COMPANY, status="processed")
    rep.statements = {"balance_sheet": (40, 40), "profit_or_loss": (41, 41)}
    rep.candidates = candidates
    return rep


def facts_of(reports):
    return {(f["fiscal_year"], f["metric"]): f for f in build_facts(reports, validate(reports))}


def test_cached_pdf_is_reused_and_a_changed_file_is_refused(tmp_path):
    calls = []

    def fetch(url):
        calls.append(url)
        return PDF

    assert load_pdf(row(2026), fetch, tmp_path) == PDF
    assert load_pdf(row(2026), fetch, tmp_path) == PDF
    assert len(calls) == 1  # the second read came from the cache
    with pytest.raises(ValueError, match="SHA-256"):
        load_pdf(row(2025, sha="0" * 64), fetch, tmp_path)


def test_validated_facts_carry_values_and_citations():
    facts = facts_of([report(2026, balanced(2026))])
    revenue = facts[(2026, "revenue")]
    assert revenue["status"] == "validated"
    assert revenue["value_pkr"] == "90000000000"
    assert revenue["citations"][0] | {"doc": "EXA-2026", "page": 41} == revenue["citations"][0]
    assert facts[(2026, "profit_after_tax")]["value_pkr"] == "-5500000000"  # a loss is valid


def test_total_debt_sums_all_four_components_with_one_citation_each():
    debt = facts_of([report(2026, balanced(2026))])[(2026, "total_debt")]
    assert debt["value_pkr"] == str((100 + 200 + 300 + 400) * 1_000_000)
    assert {c["component"] for c in debt["citations"]} == set(DEBT_COMPONENTS)


def test_total_debt_needs_every_component():
    cands = [c for c in balanced(2026) if c.metric_code != "debt.lease_liabilities"]
    debt = facts_of([report(2026, cands)])[(2026, "total_debt")]
    assert debt["status"] == "not_found"
    assert debt["value_pkr"] is None
    assert debt["reason"] == "not every debt component was found"


def test_a_flagged_line_is_shown_without_its_value():
    cash = facts_of([report(2026, balanced(2026, notes=["two candidate lines"]))])[(2026, "cash")]
    assert cash["status"] == "needs_review"
    assert cash["value_pkr"] is None
    assert cash["citations"]  # still says where to look


def test_missing_reports_and_statements_get_a_reason():
    no_pl = report(2026, [c for c in balanced(2026) if c.statement_type is BS])
    del no_pl.statements["profit_or_loss"]
    absent = Report(row(2025, sha=None), COMPANY, status="not_available")
    facts = facts_of([absent, no_pl])
    assert facts[(2026, "revenue")]["reason"] == "statement not found"
    assert facts[(2025, "cash")]["reason"] == "report not available"


def test_restatement_needs_a_validated_comparative():
    later = balanced(2026) + balanced(2025, role="prior", cash=1_300, restated=True)
    facts = facts_of([report(2025, balanced(2025)), report(2026, later)])
    cash = facts[(2025, "cash")]
    assert cash["value_pkr"] == "1234000000"  # the original report's figure stays the fact
    assert cash["restated"] == cash["restated"] | {"value_pkr": "1300000000", "labelled": True}
    assert cash["restatement_pending"] is False
    assert facts[(2025, "revenue")]["restated"] is None  # same figure: no restatement

    # Changed without a "restated" label: a warning, so the comparative is not validated.
    flagged = balanced(2026) + balanced(2025, role="prior", cash=1_300)
    pending = facts_of([report(2025, balanced(2025)), report(2026, flagged)])[(2025, "cash")]
    assert pending["restated"] is None
    assert pending["restatement_pending"] is True
