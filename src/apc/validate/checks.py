"""Validation checks on extracted fact candidates. Pure functions: facts in, results out.

Severity decides what happens to a candidate (applied in `apc.validate.service`):

- error   -> the candidate is quarantined with the check's reason; it never reaches answers
- warning -> the candidate needs human review; it is kept but flagged
- info    -> recorded for audit only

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
from dataclasses import dataclass, field
from datetime import date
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
    period_end: date
    column_role: str
    basis: str
    normalized_value: Decimal
    raw_text: str
    restated_flag: bool
    extraction_method: str
    status: str
    sign_rule: str


@dataclass(frozen=True)
class CheckResult:
    candidate_id: int
    check_name: str
    passed: bool
    severity: str  # info | warning | error
    detail: dict = field(default_factory=dict)


def _ok(f: Fact, check: str, **detail) -> CheckResult:
    return CheckResult(f.candidate_id, check, True, "info", detail)


def _fail(f: Fact, check: str, severity: str, **detail) -> CheckResult:
    return CheckResult(f.candidate_id, check, False, severity, detail)


def _s(v: Decimal) -> str:
    return format(v, "f")


def check_unit_magnitude(f: Fact) -> CheckResult:
    if f.extraction_method == "absent_line":
        return _ok(f, "unit_magnitude", note="absent line, zero by definition")
    lo, hi = MAGNITUDE.get(f.metric_code, (Decimal(0), DEBT_MAX))
    if lo <= f.normalized_value <= hi:
        return _ok(f, "unit_magnitude")
    return _fail(
        f,
        "unit_magnitude",
        "error",
        value=_s(f.normalized_value),
        low=_s(lo),
        high=_s(hi),
        hint="value outside the plausible range: check the unit header",
    )


def check_sign(f: Fact) -> CheckResult:
    v = f.normalized_value
    if (f.sign_rule == "positive" and v <= 0) or (f.sign_rule == "non_negative" and v < 0):
        return _fail(f, "sign", "error", rule=f.sign_rule, value=_s(v))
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
            values = sorted(_s(g.normalized_value) for g in group)
            results += [_fail(g, "duplicate", "error", values=values) for g in group]

    for role in ("current", "prior"):
        ta = groups.get(("total_assets", role), [])
        el = groups.get((EQ_LIAB, role), [])
        if len(ta) == 1 and len(el) == 1:
            a, b = ta[0].normalized_value, el[0].normalized_value
            diff = abs(a - b) / a if a else Decimal(1)
            if diff <= BALANCE_TOLERANCE:
                results.append(_ok(ta[0], "balance_identity", diff=_s(diff)))
            else:
                results.append(
                    _fail(
                        ta[0],
                        "balance_identity",
                        "error",
                        total_assets=_s(a),
                        equity_and_liabilities=_s(b),
                        diff=_s(diff),
                    )
                )
        elif len(ta) == 1:
            results.append(
                _fail(
                    ta[0],
                    "balance_identity",
                    "warning",
                    hint="no total of equity and liabilities found to check against",
                )
            )
        cash = groups.get(("cash", role), [])
        if len(ta) == 1 and len(cash) == 1:
            if cash[0].normalized_value <= ta[0].normalized_value:
                results.append(_ok(cash[0], "cash_within_assets"))
            else:
                results.append(
                    _fail(
                        cash[0],
                        "cash_within_assets",
                        "error",
                        cash=_s(cash[0].normalized_value),
                        total_assets=_s(ta[0].normalized_value),
                    )
                )

    for metric in ("revenue", "total_assets", "cash"):
        cur = groups.get((metric, "current"), [])
        prior = groups.get((metric, "prior"), [])
        if len(cur) != 1 or len(prior) != 1 or prior[0].normalized_value == 0:
            continue
        c, p = cur[0].normalized_value, prior[0].normalized_value
        change = abs(c - p) / abs(p)
        detail = {"current": _s(c), "prior": _s(p), "change": _s(round(change, 4))}
        if metric in YOY_ERROR and change > YOY_ERROR[metric]:
            results.append(_fail(cur[0], "yoy_change", "error", **detail))
        elif change > YOY_WARN[metric]:
            results.append(_fail(cur[0], "yoy_change", "warning", **detail))
        else:
            results.append(_ok(cur[0], "yoy_change", **detail))
    return results


def check_comparatives(facts: list[Fact]) -> list[CheckResult]:
    """Across one company's reports: compare the figure for year N in its own report (the
    canonical value) with the comparative for year N printed in the year N+1 report.

    Results attach to the comparative (prior-column) candidate, never to the canonical one:
    a restatement is disclosed, not treated as an error in the original.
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
                results.append(_ok(f, "comparative", own_report=_s(a)))
            elif restated:
                results.append(
                    CheckResult(
                        f.candidate_id,
                        "comparative",
                        False,
                        "info",
                        {
                            "own_report": _s(a),
                            "comparative": _s(b),
                            "note": "restated in the later report",
                        },
                    )
                )
            else:
                results.append(
                    _fail(
                        f,
                        "comparative",
                        "warning",
                        own_report=_s(a),
                        comparative=_s(b),
                        note="differs without a 'restated' label",
                    )
                )
    return results
