"""Build the dashboard's data snapshot from the source PDFs, without a database.

Runs the pipeline's own stages: a polite download checked against the manifest's SHA-256,
then parse, statement detection, rules and validation checks. It groups the result the way
dbt's `fct_financial_fact` does: the current-year column of each year's own report; total
debt only when all four components are printed; and a restatement only once every line
behind the next year's comparative is validated.

Only validated values are written. A fact that needs review or failed a check keeps its
status and citations but has no value, so the dashboard can say why it is empty. No LLM is
used: the snapshot is what the rules alone can find and validate.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from apc.extract.rules import (
    EXTRACTOR_VERSION,
    Candidate,
    apply_rules,
    period_end,
    statement_rows,
)
from apc.extract.statements import DETECTOR_VERSION, find_statements, primary_sections
from apc.manifest import Company, ManifestRow, ManifestStatus
from apc.parse.pdf import PARSER_VERSION, ParsedPage, parse_pdf
from apc.validate.checks import VALIDATOR_VERSION
from apc.validate.service import flagged_at_extraction, run_checks

log = logging.getLogger(__name__)

SNAPSHOT_VERSION = 1
BASIS = "unconsolidated"

# code -> (name, definition, sign rule), as seeded in ops.metric (migrations 0004 and 0006).
METRICS: dict[str, tuple[str, str, str]] = {
    "revenue": (
        "Revenue",
        "Net sales after sales tax, excise duty and discounts, as stated on the statement "
        "of profit or loss.",
        "positive",
    ),
    "profit_after_tax": (
        "Profit after tax",
        "Profit or (loss) for the year after taxation, before other comprehensive income.",
        "any",
    ),
    "total_debt": (
        "Total debt",
        "Long-term financing + its current portion + short-term borrowings + lease "
        "liabilities. Shown only when all four are printed.",
        "non_negative",
    ),
    "total_assets": (
        "Total assets",
        "Total assets as stated on the statement of financial position.",
        "positive",
    ),
    "cash": (
        "Cash and bank balances",
        "Cash and bank balances as stated; short-term investments excluded.",
        "non_negative",
    ),
}
DEBT_COMPONENTS: dict[str, str] = {
    "debt.long_term_financing": "Long-term financing",
    "debt.current_portion_ltf": "Current portion of long-term financing",
    "debt.short_term_borrowings": "Short-term borrowings",
    "debt.lease_liabilities": "Lease liabilities",
}
SIGN_RULES = {
    **{code: rule for code, (_, _, rule) in METRICS.items()},
    **dict.fromkeys(DEBT_COMPONENTS, "non_negative"),
    "check.total_equity_and_liabilities": "positive",
}


@dataclass
class Report:
    """One annual report and what came out of it."""

    row: ManifestRow
    company: Company
    status: str  # processed | not_available | download_failed | hash_mismatch
    note: str = ""
    pages: int = 0
    statements: dict[str, tuple[int, int]] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)

    @property
    def doc_id(self) -> str:
        return f"{self.row.ticker}-{self.row.fiscal_year}"


Fetch = Callable[[str], bytes]


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_pdf(row: ManifestRow, fetch: Fetch, cache_dir: Path) -> bytes:
    """The report's bytes, from the cache or a polite download. Raises ValueError when the
    bytes don't match the manifest's hash (the file changed since it was ingested)."""
    if not row.sha256:
        raise ValueError("the manifest has no SHA-256 for this report")
    path = cache_dir / f"{row.ticker}-{row.fiscal_year}-{row.sha256[:16]}.pdf"
    if path.exists():
        data = path.read_bytes()
        if _sha256(data) == row.sha256:
            return data
    data = fetch(row.source_url)
    if _sha256(data) != row.sha256:
        raise ValueError(f"SHA-256 differs from the manifest ({_sha256(data)[:12]}…)")
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def load_pages(data: bytes, sha: str, parsed_dir: Path) -> list[ParsedPage]:
    path = parsed_dir / f"{sha}-{PARSER_VERSION}.json.gz"
    if path.exists():
        return [ParsedPage.from_dict(p) for p in json.loads(gzip.decompress(path.read_bytes()))]
    pages = parse_pdf(data)  # no OCR: pages without a text layer stay empty
    parsed_dir.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps([p.to_dict() for p in pages]).encode()))
    return pages


def extract(report: Report, pages: list[ParsedPage]) -> None:
    fy = report.row.fiscal_year
    primary = primary_sections(find_statements(pages, fy))
    report.pages = len(pages)
    report.statements = {t.value: (s.page_start, s.page_end) for t, s in primary.items()}
    result = apply_rules(statement_rows(pages, primary, fy), fy, report.company.fy_end_month)
    report.candidates, report.missing = result.candidates, result.missing


def validate(reports: list[Report]) -> dict[int, str]:
    """Candidate statuses keyed by id(candidate), decided as `apc validate` decides them
    (no human review decisions exist outside the database)."""
    rows, by_id = [], {}
    companies = {t: i for i, t in enumerate(sorted({r.row.ticker for r in reports}))}
    for rep in reports:
        for c in rep.candidates:
            status = "needs_review" if (c.notes or c.method == "absent_line") else "extracted"
            row = {
                "candidate_id": id(c),
                "document_id": rep.doc_id,
                "company_id": companies[rep.row.ticker],
                "metric_code": c.metric_code,
                "fiscal_year": c.fiscal_year,
                "report_year": rep.row.fiscal_year,
                "period_end": c.period_end,
                "column_role": c.column_role,
                "basis": BASIS,
                "normalized_value": c.normalized_value,
                "raw_text": c.raw_text,
                "restated_flag": c.restated,
                "extraction_method": c.method,
                "status": status,
                "notes": c.notes,
                "sign_rule": SIGN_RULES[c.metric_code],
            }
            rows.append(row)
            by_id[id(c)] = row
    results = run_checks(rows)
    failed: dict[int, set[str]] = {}
    for r in results:
        if not r.passed and r.severity in ("error", "warning"):
            failed.setdefault(r.candidate_id, set()).add(r.severity)
    out = {}
    for cid, row in by_id.items():
        sev = failed.get(cid, set())
        if "error" in sev:
            out[cid] = "quarantined"
        elif sev or flagged_at_extraction(row):
            out[cid] = "needs_review"
        else:
            out[cid] = "validated"
    return out


def _value(v: Decimal) -> str:
    return format(v.quantize(Decimal(1)), "f")


def _citation(rep: Report, c: Candidate, status: str) -> dict:
    return {
        "doc": rep.doc_id,
        "page": c.page_no,
        "bbox": list(c.bbox) if c.bbox else None,
        "label": c.raw_label,
        "printed": c.raw_text,
        "unit_scale": c.unit_scale,
        "component": c.metric_code,
        "status": status,
    }


def _group(
    lines: list[tuple[Report, Candidate]], statuses: dict[int, str], metric: str
) -> dict | None:
    """One fact (or comparative) from its printed lines; total debt needs all four parts."""
    if metric == "total_debt":
        lines = [(r, c) for r, c in lines if c.metric_code in DEBT_COMPONENTS]
        if {c.metric_code for _, c in lines} != set(DEBT_COMPONENTS):
            return None
    else:
        lines = [(r, c) for r, c in lines if c.metric_code == metric]
    if not lines:
        return None
    lines.sort(key=lambda rc: (rc[1].metric_code, rc[1].page_no, rc[1].line_no))
    st = [statuses[id(c)] for _, c in lines]
    status = (
        "validated"
        if all(s == "validated" for s in st)
        else "quarantined"
        if "quarantined" in st
        else "needs_review"
    )
    return {
        "status": status,
        "value": sum((c.normalized_value for _, c in lines), Decimal(0)),
        "labelled_restated": any(c.restated for _, c in lines),
        "citations": [_citation(r, c, statuses[id(c)]) for r, c in lines],
    }


def build_facts(reports: list[Report], statuses: dict[int, str]) -> list[dict]:
    by_report = {(r.row.ticker, r.row.fiscal_year): r for r in reports}
    tickers = sorted({r.row.ticker for r in reports})
    years = sorted({r.row.fiscal_year for r in reports})
    facts = []
    for t in tickers:
        for fy in years:
            rep = by_report.get((t, fy))
            nxt = by_report.get((t, fy + 1))
            current = [
                (rep, c)
                for c in (rep.candidates if rep else [])
                if c.column_role == "current" and c.fiscal_year == fy
            ]
            prior = [
                (nxt, c)
                for c in (nxt.candidates if nxt else [])
                if c.column_role == "prior"
                and c.fiscal_year == fy
                and statuses[id(c)] in ("validated", "needs_review")
            ]
            for metric in METRICS:
                fact = _group(current, statuses, metric)
                out: dict = {"ticker": t, "fiscal_year": fy, "metric": metric}
                if fact is None:
                    out.update(status="not_found", value_pkr=None, citations=[])
                    out["reason"] = _missing_reason(rep, metric)
                    facts.append(out)
                    continue
                ok = fact["status"] == "validated"
                out.update(
                    status=fact["status"],
                    value_pkr=_value(fact["value"]) if ok else None,
                    citations=fact["citations"],
                )
                cmp = _group(prior, statuses, metric)
                differs = cmp is not None and cmp["value"] != fact["value"]
                cmp_ok = cmp is not None and cmp["status"] == "validated"
                out["restatement_pending"] = bool(differs and not cmp_ok)
                out["restated"] = (
                    {
                        "value_pkr": _value(cmp["value"]),
                        "labelled": cmp["labelled_restated"],
                        "citations": cmp["citations"],
                    }
                    if differs and cmp_ok and cmp is not None
                    else None
                )
                facts.append(out)
    return facts


def _missing_reason(rep: Report | None, metric: str) -> str:
    if rep is None or rep.status != "processed":
        return "report not available"
    statement = "profit_or_loss" if metric in ("revenue", "profit_after_tax") else "balance_sheet"
    if statement not in rep.statements:
        return "statement not found"
    if metric == "total_debt":
        return "not every debt component was found"
    return "line not found"


def build(
    rows: Iterable[ManifestRow],
    companies: dict[str, Company],
    *,
    fetch: Fetch,
    cache_dir: Path,
    parsed_dir: Path,
    git_sha: str,
    generated_at: str,
    workers: int = 1,
) -> dict:
    """Download serially (one request every few seconds per host), then parse the reports in
    up to `workers` processes: parsing a 200-page report takes minutes, downloading seconds."""
    reports: list[Report] = []
    downloaded: list[tuple[Report, bytes]] = []
    for row in rows:
        rep = Report(row, companies[row.ticker], status="processed")
        reports.append(rep)
        if row.status != ManifestStatus.INGESTED or not row.sha256:
            rep.status, rep.note = "not_available", f"manifest status: {row.status.value}"
            continue
        try:
            data = load_pdf(row, fetch, cache_dir)
        except ValueError as e:
            rep.status, rep.note = "hash_mismatch", str(e)
            continue
        except Exception as e:  # blocked, timeout, HTTP error: recorded, never retried here
            rep.status, rep.note = "download_failed", f"{type(e).__name__}: {e}"
            continue
        downloaded.append((rep, data))
    if workers > 1 and len(downloaded) > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(load_pages, data, rep.row.sha256, parsed_dir)
                for rep, data in downloaded
            ]
            parsed = [f.result() for f in futures]
    else:
        parsed = [load_pages(data, rep.row.sha256, parsed_dir) for rep, data in downloaded]
    for (rep, _), pages in zip(downloaded, parsed, strict=True):
        extract(rep, pages)
        log.info("%s: %d candidates, missing %s", rep.doc_id, len(rep.candidates), rep.missing)
    statuses = validate([r for r in reports if r.status == "processed"])
    facts = build_facts(reports, statuses)
    return {
        "version": SNAPSHOT_VERSION,
        "generated_at": generated_at,
        "git_sha": git_sha,
        "pipeline": {
            "parser": PARSER_VERSION,
            "detector": DETECTOR_VERSION,
            "extractor": EXTRACTOR_VERSION,
            "validator": VALIDATOR_VERSION,
            "llm_fallback": False,
        },
        "basis": BASIS,
        "metrics": [
            {"code": code, "name": name, "definition": definition}
            for code, (name, definition, _) in METRICS.items()
        ],
        "debt_components": DEBT_COMPONENTS,
        "companies": [
            {"ticker": t, "name": c.legal_name, "psx_url": c.psx_url}
            for t, c in sorted(companies.items())
        ],
        "documents": [
            {
                "id": r.doc_id,
                "ticker": r.row.ticker,
                "fiscal_year": r.row.fiscal_year,
                "period_end": period_end(r.row.fiscal_year, r.company.fy_end_month).isoformat(),
                "label": r.row.source_label,
                "url": r.row.source_url,
                "sha256": r.row.sha256,
                "status": r.status,
                "note": r.note,
                "pages": r.pages,
                "statements": r.statements,
            }
            for r in reports
        ],
        "facts": facts,
    }
