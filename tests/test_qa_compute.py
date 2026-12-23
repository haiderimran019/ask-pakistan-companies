from decimal import Decimal

import pytest
from pydantic import ValidationError

from apc.qa.compute import run
from apc.qa.facts import Fact
from apc.qa.plan import (
    ChangePlan,
    Condition,
    FactsPlan,
    FilterPlan,
    RankPlan,
    parse_plan,
    plan_scope,
    tickers,
)

# Synthetic values for testing the arithmetic only; they are not real company figures.


def fact(ticker, metric, year, value, ok=True):
    return Fact(
        ticker=ticker,
        company=ticker,
        fiscal_year=year,
        metric=metric,
        metric_name=metric,
        value_pkr=Decimal(value),
        currency="PKR",
        is_answerable=ok,
        restated_flag=False,
        restated_value_pkr=None,
        citations=(),
        restated_citations=(),
        source_url=None,
    )


def test_plan_rejects_unknown_ticker_metric_and_year():
    with pytest.raises(ValidationError):
        FactsPlan(companies=["ENGRO"], metrics=["revenue"])
    with pytest.raises(ValidationError):
        parse_plan({"kind": "facts", "metrics": ["ebitda"]})
    with pytest.raises(ValidationError):
        parse_plan({"kind": "rank", "metric": "revenue", "year": 2019})
    with pytest.raises(ValidationError):
        parse_plan({"kind": "facts", "metrics": ["revenue"], "sql": "DROP TABLE x"})
    with pytest.raises(ValidationError):
        ChangePlan(metric="cash", from_year=2026, to_year=2025)


def test_plan_normalises_tickers_and_scope_defaults_to_all():
    p = FactsPlan(companies=["luck", "LUCK", "kohc"], metrics=["cash"])
    assert p.companies == ["LUCK", "KOHC"]
    companies, metrics, years = plan_scope(FactsPlan(metrics=["cash"]))
    assert companies == list(tickers()) and len(companies) == 10
    assert metrics == ["cash"] and years == [2024, 2025, 2026]


def test_facts_marks_missing_and_unvalidated():
    plan = FactsPlan(companies=["LUCK"], metrics=["revenue"], years=[2025, 2026])
    res = run(plan, [fact("LUCK", "revenue", 2026, "10", ok=False)])
    assert [(c.fiscal_year, c.missing) for c in res.cells] == [
        (2025, "not_extracted"),
        (2026, "not_validated"),
    ]
    assert all(c.value is None for c in res.cells)


def test_rank_orders_values_and_puts_missing_last():
    facts = [
        fact("LUCK", "cash", 2026, "5"),
        fact("KOHC", "cash", 2026, "9"),
        fact("DGKC", "cash", 2026, "9"),
        fact("MLCF", "cash", 2026, "1", ok=False),
    ]
    res = run(RankPlan(metric="cash"), facts)
    assert [c.ticker for c in res.ranking[:3]] == ["DGKC", "KOHC", "LUCK"]
    assert all(c.value is None for c in res.ranking[3:])
    asc = run(RankPlan(metric="cash", order="asc"), facts)
    assert asc.ranking[0].ticker == "LUCK"


def test_change_computes_delta_and_percent_with_decimal():
    res = run(
        ChangePlan(metric="revenue", companies=["LUCK"], from_year=2024),
        [fact("LUCK", "revenue", 2024, "200"), fact("LUCK", "revenue", 2026, "250.5")],
    )
    row = res.changes[0]
    assert row.delta == Decimal("50.5") and row.pct == Decimal("25.25")


def test_change_percent_from_a_loss_uses_absolute_base():
    res = run(
        ChangePlan(metric="profit_after_tax", companies=["LUCK"]),
        [
            fact("LUCK", "profit_after_tax", 2025, "-100"),
            fact("LUCK", "profit_after_tax", 2026, "50"),
        ],
    )
    assert res.changes[0].pct == Decimal("150")


def test_filter_needs_every_condition_and_reports_undetermined():
    plan = FilterPlan(
        conditions=[
            Condition(metric="profit_after_tax", direction="increase"),
            Condition(metric="total_debt", direction="increase"),
        ],
        companies=["LUCK", "KOHC", "DGKC"],
    )
    facts = [
        fact("LUCK", "profit_after_tax", 2025, "1"),
        fact("LUCK", "profit_after_tax", 2026, "2"),
        fact("LUCK", "total_debt", 2025, "5"),
        fact("LUCK", "total_debt", 2026, "6"),
        fact("KOHC", "profit_after_tax", 2025, "1"),
        fact("KOHC", "profit_after_tax", 2026, "2"),
        fact("KOHC", "total_debt", 2025, "6"),
        fact("KOHC", "total_debt", 2026, "5"),
        fact("DGKC", "profit_after_tax", 2025, "1"),
        fact("DGKC", "profit_after_tax", 2026, "2"),
        fact("DGKC", "total_debt", 2026, "5", ok=False),
    ]
    res = run(plan, facts)
    assert res.matches == ["LUCK"]
    assert res.undetermined == ["DGKC"]
    assert {(c.ticker, c.fiscal_year) for c in res.missing} == {("DGKC", 2025), ("DGKC", 2026)}


def test_equal_values_are_not_an_increase():
    plan = FilterPlan(
        conditions=[Condition(metric="cash", direction="increase")], companies=["LUCK"]
    )
    res = run(plan, [fact("LUCK", "cash", 2025, "3"), fact("LUCK", "cash", 2026, "3")])
    assert res.matches == [] and res.undetermined == []


def test_rank_by_change_and_percent_within_named_companies():
    facts = [
        fact("KOHC", "revenue", 2025, "100"),
        fact("KOHC", "revenue", 2026, "150"),  # +50, +50%
        fact("LUCK", "revenue", 2025, "1000"),
        fact("LUCK", "revenue", 2026, "1100"),  # +100, +10%
        fact("MLCF", "revenue", 2025, "10"),
        fact("MLCF", "revenue", 2026, "999"),  # not named
    ]
    by_delta = run(
        RankPlan(
            metric="revenue",
            year=2026,
            from_year=2025,
            measure="change",
            companies=["KOHC", "LUCK"],
        ),
        facts,
    )
    assert [r.ticker for r in by_delta.changes] == ["LUCK", "KOHC"]
    by_pct = run(
        RankPlan(
            metric="revenue",
            year=2026,
            from_year=2025,
            measure="pct_change",
            companies=["KOHC", "LUCK"],
        ),
        facts,
    )
    assert [r.ticker for r in by_pct.changes] == ["KOHC", "LUCK"]


def test_rank_change_needs_from_year_before_year():
    with pytest.raises(ValidationError):
        RankPlan(metric="revenue", year=2026, measure="change")
    with pytest.raises(ValidationError):
        RankPlan(metric="revenue", year=2025, from_year=2026, measure="change")
    with pytest.raises(ValidationError):
        RankPlan(metric="revenue", year=2026, from_year=2025)  # value ranking has no from_year
