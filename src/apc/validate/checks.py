"""Validation checks on extracted fact candidates. Pure functions: facts in, results out.

Severity decides what happens to a candidate (applied in `apc.snapshot.validate`):

- error   -> quarantined: never shown
- warning -> needs_review: the fact stays empty, with its citations
- info    -> no effect (a labelled restatement, or a passed check)

Checks (per document unless noted):

| check              | what it catches                                          | severity |
|--------------------|----------------------------------------------------------|----------|
| unit_magnitude     | value outside a plausible PKR range (wrong unit scale)   | error    |
| sign               | negative revenue/assets/cash/debt                        | error    |
| duplicate          | two different values for one headline metric and column  | error    |
| balance_identity   | total assets != total equity and liabilities (+-0.5%)    | error    |
| cash_within_assets | cash larger than total assets                            | error    |
| yoy_change         | unusual change between the two columns of one report     | warn/err |
| comparative        | (across reports) next year's comparative differs from    | info/warn|
|                    | this year's figure: restated, or changed without a label |          |
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

VALIDATOR_VERSION = "validate-v1"
EQ_LIAB = "check.total_equity_and_liabilities"
HEADLINE = ("revenue", "profit_after_tax", "total_assets", "cash")
SINGLE_VALUED = (*HEADLINE, EQ_LIAB)
BALANCE_TOLERANCE = Decimal("0.005")

# Plausible PKR ranges for a listed cement company (values outside are almost surely a
# unit-scale error: a figure in thousands read as rupees, or the reverse).
B = Decimal(1_000_000_000)
MAGNITUDE: dict[str, tuple[Decimal, Decimal]] = {
    "revenue": (Decimal("0.1") * B, Decimal(50_000) * B),
    "total_assets": (Decimal("0.1") * B, Decimal(50_000) * B),
    EQ_LIAB: (Decimal("0.1") * B, Decimal(50_000) * B),
    "profit_after_tax": (Decimal(-10_000) * B, Decimal(10_000) * B),
    "cash": (Decimal(0), Decimal(5_000) * B),
}
DEBT_MAX = Decimal(50_000) * B

YOY_WARN = {"revenue": Decimal(1), "total_assets": Decimal(1), "cash": Decimal(5)}
YOY_ERROR = {"revenue": Decimal(9), "total_assets": Decimal(9)}  # a 10x jump: a unit error


@dataclass(frozen=True)
class Fact:
    candidate_id: int
    document_id: str
    company_id: int
    metric_code: str
    fiscal_year: int  # the year of this column's period
    report_year: int  # the fiscal year of the report it came from
    column_role: str
    basis: str
    normalized_value: Decimal
    restated_flag: bool
    extraction_method: str
    sign_rule: str


@dataclass(frozen=True)
class CheckResult:
    candidate_id: int
    check_name: str
    passed: bool
    severity: str  # info | warning | error


def _ok(f: Fact, check: str) -> CheckResult:
    return CheckResult(f.candidate_id, check, True, "info")


def _fail(f: Fact, check: str, severity: str) -> CheckResult:
    return CheckResult(f.candidate_id, check, False, severity)


def check_unit_magnitude(f: Fact) -> CheckResult:
    if f.extraction_method == "absent_line":  # zero by definition
        return _ok(f, "unit_magnitude")
    lo, hi = MAGNITUDE.get(f.metric_code, (Decimal(0), DEBT_MAX))
    if lo <= f.normalized_value <= hi:
        return _ok(f, "unit_magnitude")
    return _fail(f, "unit_magnitude", "error")  # outside the plausible range: wrong unit


def check_sign(f: Fact) -> CheckResult:
    v = f.normalized_value
    if (f.sign_rule == "positive" and v <= 0) or (f.sign_rule == "non_negative" and v < 0):
        return _fail(f, "sign", "error")
    return _ok(f, "sign")


def _by(facts: list[Fact], *keys: str) -> dict[tuple, list[Fact]]:
    out: dict[tuple, list[Fact]] = defaultdict(list)
    for f in facts:
        out[tuple(getattr(f, k) for k in keys)].append(f)
    return out


def _sum(facts: list[Fact]) -> Decimal:
    return sum((f.normalized_value for f in facts), Decimal(0))


def check_document(facts: list[Fact]) -> list[CheckResult]:
    """All per-document checks for the facts of one document."""
    results = [r for f in facts for r in (check_unit_magnitude(f), check_sign(f))]
    groups = _by(facts, "metric_code", "column_role")

    for (metric, _role), group in groups.items():
        if metric in SINGLE_VALUED and len({g.normalized_value for g in group}) > 1:
            results += [_fail(g, "duplicate", "error") for g in group]

    for role in ("current", "prior"):
        ta = groups.get(("total_assets", role), [])
        el = groups.get((EQ_LIAB, role), [])
        if len(ta) == 1 and len(el) == 1:
            a, b = ta[0].normalized_value, el[0].normalized_value
            diff = abs(a - b) / a if a else Decimal(1)
            ok = diff <= BALANCE_TOLERANCE
            results.append(
                _ok(ta[0], "balance_identity") if ok else _fail(ta[0], "balance_identity", "error")
            )
        elif len(ta) == 1:  # no total of equity and liabilities found to check against
            results.append(_fail(ta[0], "balance_identity", "warning"))
        cash = groups.get(("cash", role), [])
        if len(ta) == 1 and len(cash) == 1:
            if cash[0].normalized_value <= ta[0].normalized_value:
                results.append(_ok(cash[0], "cash_within_assets"))
            else:
                results.append(_fail(cash[0], "cash_within_assets", "error"))

    for metric in ("revenue", "total_assets", "cash"):
        cur = groups.get((metric, "current"), [])
        prior = groups.get((metric, "prior"), [])
        if len(cur) != 1 or len(prior) != 1 or prior[0].normalized_value == 0:
            continue
        c, p = cur[0].normalized_value, prior[0].normalized_value
        change = abs(c - p) / abs(p)
        if metric in YOY_ERROR and change > YOY_ERROR[metric]:
            results.append(_fail(cur[0], "yoy_change", "error"))
        elif change > YOY_WARN[metric]:
            results.append(_fail(cur[0], "yoy_change", "warning"))
        else:
            results.append(_ok(cur[0], "yoy_change"))
    return results


def check_comparatives(facts: list[Fact]) -> list[CheckResult]:
    """Across one company's reports: compare the figure for year N in its own report (the
    canonical value) with the comparative for year N printed in the year N+1 report.

    Results attach to the comparative (prior-column) candidate, never to the canonical one:
    a restatement is disclosed, not treated as an error in the original. A labelled
    restatement is info; a change without a 'restated' label is a warning.
    """
    results: list[CheckResult] = []
    groups = _by(facts, "company_id", "metric_code", "basis", "fiscal_year")
    for (_company, _metric, _basis, year), group in groups.items():
        own = [f for f in group if f.column_role == "current" and f.report_year == year]
        later = [f for f in group if f.column_role == "prior" and f.report_year == year + 1]
        if not own or not later:
            continue
        a, b = _sum(own), _sum(later)  # debt components may span several rows
        restated = any(f.restated_flag for f in later)
        for f in later:
            if a == b:
                results.append(_ok(f, "comparative"))
            else:
                results.append(_fail(f, "comparative", "info" if restated else "warning"))
    return results


def run_checks(rows: list[dict]) -> list[CheckResult]:
    """Every check over candidate rows (dicts with Fact's fields): per document, then across
    reports for comparatives."""
    facts = [
        Fact(
            r["candidate_id"],
            r["document_id"],
            r["company_id"],
            r["metric_code"],
            r["fiscal_year"],
            r["report_year"],
            r["column_role"],
            r["basis"],
            Decimal(r["normalized_value"]),
            r["restated_flag"],
            r["extraction_method"],
            r["sign_rule"],
        )
        for r in rows
    ]
    by_doc: dict[str, list[Fact]] = defaultdict(list)
    for f in facts:
        by_doc[f.document_id].append(f)
    results = [r for doc_facts in by_doc.values() for r in check_document(doc_facts)]
    return results + check_comparatives(facts)
