from datetime import date
from decimal import Decimal

from apc.validate.checks import EQ_LIAB, Fact, check_comparatives, check_document

SIGN = {
    "revenue": "positive",
    "total_assets": "positive",
    EQ_LIAB: "positive",
    "cash": "non_negative",
    "profit_after_tax": "any",
}
_ids = iter(range(1, 10_000))


def fact(metric, value, role="current", report_year=2026, restated=False, method="rule:x"):
    year = report_year if role == "current" else report_year - 1
    return Fact(
        next(_ids),
        f"doc{report_year}",
        1,
        metric,
        year,
        report_year,
        date(year, 6, 30),
        role,
        "unconsolidated",
        Decimal(value),
        str(value),
        restated,
        method,
        "extracted",
        SIGN.get(metric, "non_negative"),
    )


def by_check(results, name):
    return [r for r in results if r.check_name == name]


def good_doc():
    return [
        fact("revenue", 90_000_000_000),
        fact("revenue", 82_000_000_000, "prior"),
        fact("total_assets", 120_000_000_000),
        fact("total_assets", 110_000_000_000, "prior"),
        fact(EQ_LIAB, 120_000_000_000),
        fact(EQ_LIAB, 110_000_000_000, "prior"),
        fact("cash", 1_000_000_000),
        fact("cash", 900_000_000, "prior"),
        fact("profit_after_tax", -2_000_000_000),
        fact("profit_after_tax", 3_000_000_000, "prior"),
        fact("debt.lease_liabilities", 0, method="absent_line"),
    ]


def test_clean_document_has_no_failures():
    results = check_document(good_doc())
    assert [r for r in results if not r.passed] == []
    assert len(by_check(results, "balance_identity")) == 2


def test_unit_error_is_caught_by_magnitude():
    doc = good_doc()
    doc[0] = fact("revenue", 90_000_000)  # read in thousands as rupees: 1000x too small
    [r] = [r for r in by_check(check_document(doc), "unit_magnitude") if not r.passed]
    assert r.severity == "error"


def test_negative_revenue_and_cash_fail_sign():
    doc = [fact("revenue", -5_000_000_000), fact("cash", -1)]
    assert {r.severity for r in by_check(check_document(doc), "sign") if not r.passed} == {"error"}


def test_loss_is_a_valid_profit_after_tax():
    assert all(r.passed for r in by_check(check_document(good_doc()), "sign"))


def test_balance_identity_tolerance():
    doc = good_doc()
    doc[4] = fact(EQ_LIAB, 120_500_000_000)  # 0.42% off: rounding, passes
    assert all(r.passed for r in by_check(check_document(doc), "balance_identity"))
    doc[4] = fact(EQ_LIAB, 121_000_000_000)  # 0.83% off: fails
    failed = [r for r in by_check(check_document(doc), "balance_identity") if not r.passed]
    assert len(failed) == 1 and failed[0].severity == "error"


def test_missing_other_side_is_a_warning_not_an_error():
    doc = [f for f in good_doc() if f.metric_code != EQ_LIAB]
    r = by_check(check_document(doc), "balance_identity")
    assert {x.severity for x in r} == {"warning"}


def test_conflicting_duplicates_are_errors():
    doc = [*good_doc(), fact("revenue", 91_000_000_000)]
    dup = by_check(check_document(doc), "duplicate")
    assert len(dup) == 2 and all(r.severity == "error" for r in dup)


def test_yoy_warning_and_error():
    doc = good_doc()
    doc[0] = fact("revenue", 200_000_000_000)  # +144%: unusual
    [w] = by_check(check_document(doc), "yoy_change")[:1]
    assert (w.passed, w.severity) == (False, "warning")
    doc[0] = fact("revenue", 900_000_000_000)  # 11x: unit error between columns
    errs = [r for r in by_check(check_document(doc), "yoy_change") if not r.passed]
    assert errs[0].severity == "error"


def test_cash_cannot_exceed_total_assets():
    doc = good_doc()
    doc[6] = fact("cash", 130_000_000_000)
    r = [x for x in by_check(check_document(doc), "cash_within_assets") if not x.passed]
    assert r and r[0].severity == "error"


def test_comparative_match_restated_and_unlabelled_change():
    own = fact("revenue", 82_000_000_000, report_year=2025)
    same = fact("revenue", 82_000_000_000, "prior", report_year=2026)
    assert check_comparatives([own, same])[0].passed

    restated = fact("revenue", 81_000_000_000, "prior", report_year=2026, restated=True)
    [r] = check_comparatives([own, restated])
    assert (r.passed, r.severity, r.candidate_id) == (False, "info", restated.candidate_id)

    changed = fact("revenue", 81_000_000_000, "prior", report_year=2026)
    [r] = check_comparatives([own, changed])
    assert (r.passed, r.severity) == (False, "warning")


def test_comparative_sums_debt_component_rows():
    own = [
        fact("debt.long_term_financing", 10, report_year=2025),
        fact("debt.long_term_financing", 5, report_year=2025),
    ]
    later = [fact("debt.long_term_financing", 15, "prior", report_year=2026)]
    assert all(r.passed for r in check_comparatives(own + later))
