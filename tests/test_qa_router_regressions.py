"""One test per confirmed finding from the QA-core review. Each states the question that used
to be answered wrongly and what the router must do instead: give the right plan, or refuse /
defer instead of guessing."""

import pytest

from apc.qa.plan import ChangePlan, FactsPlan, FilterPlan, RankPlan
from apc.qa.router import find_years, route_by_rules


def rules(q):
    return route_by_rules(q)


def refused(q):
    d = rules(q)
    return d is not None and d.route == "unanswerable"


def deferred_or_refused(q):
    d = rules(q)
    return d is None or d.route == "unanswerable"


# [0] rank words must be whole words; "top line"/"bottom line" are metrics, not rank cues
def test_bestway_is_not_best():
    d = rules("What was Bestway's revenue in FY2025?")
    assert isinstance(d.plan, FactsPlan) and d.plan.companies == ["BWCL"]


def test_top_line_is_revenue_not_a_ranking():
    d = rules("What was Kohat's top line in FY2026?")
    assert isinstance(d.plan, FactsPlan) and d.plan.metrics == ["revenue"]


# [1] a ranking keeps the companies named
def test_rank_among_named_companies():
    d = rules("Which had the highest revenue in FY2025, Lucky or Kohat?")
    assert isinstance(d.plan, RankPlan) and d.plan.companies == ["LUCK", "KOHC"]


# [2][22] loss wording inverts the order
def test_biggest_loss_is_lowest_profit():
    d = rules("Which company had the biggest loss in FY2024?")
    assert isinstance(d.plan, RankPlan)
    assert d.plan.metric == "profit_after_tax" and d.plan.order == "asc"


# [3][21] ordinals, number words and growth superlatives
def test_second_highest_names_two():
    d = rules("Which company had the second highest revenue in FY2026?")
    assert isinstance(d.plan, RankPlan) and d.plan.limit == 2


def test_top_five_number_word():
    d = rules("top five companies by total assets in FY2025")
    assert isinstance(d.plan, RankPlan) and d.plan.limit == 5


def test_grew_the_most_ranks_change():
    d = rules("Which company's revenue grew the most from FY2024 to FY2026?")
    assert isinstance(d.plan, RankPlan) and d.plan.measure == "change"
    assert (d.plan.from_year, d.plan.year, d.plan.order) == (2024, 2026, "desc")


def test_biggest_increase_in_debt_ranks_change():
    d = rules("Which company had the biggest increase in debt between FY2025 and FY2026?")
    assert isinstance(d.plan, RankPlan) and d.plan.metric == "total_debt"
    assert d.plan.measure == "change"


def test_biggest_decline_flips_order():
    d = rules("Which company saw the biggest decline in cash between FY2025 and FY2026?")
    assert isinstance(d.plan, RankPlan) and d.plan.order == "asc"


def test_fastest_growth_ranks_percent():
    d = rules("Which company had the fastest revenue growth from FY2025 to FY2026?")
    assert isinstance(d.plan, RankPlan) and d.plan.measure == "pct_change"


# [4][17] fiscal-year ranges mean the year ending in June of the second year
@pytest.mark.parametrize(
    "text,expected",
    [
        ("FY2024-25", [2025]),
        ("2025-26", [2026]),
        ("FY25-26", [2026]),
        ("2024/25", [2025]),
        ("FY2023-24", [2024]),
    ],
)
def test_fiscal_ranges(text, expected):
    assert find_years(text)[0] == expected


def test_2023_24_is_answered_as_fy2024():
    d = rules("What was Lucky's revenue in 2023-24?")
    assert isinstance(d.plan, FactsPlan) and d.plan.years == [2024]


# [5] a single FY2024 in a change question can't be compared: FY2023 isn't covered
def test_change_in_fy2024_alone_is_refused():
    d = rules("How much did Kohat's revenue grow in FY2024?")
    assert d.route == "unanswerable" and d.reason.startswith("not_covered_year:FY2023")


def test_change_in_single_year_compares_previous():
    d = rules("How much did Kohat's revenue grow in FY2025?")
    assert isinstance(d.plan, ChangePlan) and (d.plan.from_year, d.plan.to_year) == (2024, 2025)


# [6] "three years" means all three
def test_three_years_means_all_years():
    d = rules("Show Cherat's cash over the three years")
    assert isinstance(d.plan, FactsPlan) and d.plan.years == []


# [10][30] cross-sectional comparisons are side-by-side facts, not changes
def test_more_cash_than_debt_is_facts():
    d = rules("Which companies have more cash than debt in FY2026?")
    assert isinstance(d.plan, FactsPlan)
    assert set(d.plan.metrics) == {"cash", "total_debt"}


def test_who_has_more_a_or_b_is_facts():
    d = rules("Who has more revenue, Lucky or Kohat?")
    assert isinstance(d.plan, FactsPlan) and d.plan.companies == ["LUCK", "KOHC"]


# [18] an unknown company is refused, never answered for all ten
@pytest.mark.parametrize(
    "q",
    [
        "What is Gharibwal's revenue?",
        "What was Engro's profit in FY2025?",
        "Revenue of Gharibwal in 2025",
    ],
)
def test_unknown_company_refused(q):
    d = rules(q)
    assert d.route == "unanswerable" and d.reason.startswith("not_covered_company")


def test_no_company_and_no_all_cue_is_not_guessed():
    assert rules("revenue in FY2025") is None


# [19] negated conditions are refused
def test_negation_refused():
    d = rules("Which companies did not take on more debt between FY2025 and FY2026?")
    assert d.route == "unanswerable" and d.reason == "unsupported_condition"


# [20] all-caps metric words are not unknown companies
@pytest.mark.parametrize(
    "q",
    [
        "What was Lucky's CASH in FY2026?",
        "KOHC NET SALES FY2025",
        "WHAT WAS KOHAT'S REVENUE IN FY2025?",
    ],
)
def test_all_caps_is_not_an_unknown_company(q):
    d = rules(q)
    assert d is not None and d.route == "numeric"


# [23] direction carries across "and"
def test_direction_carries_across_and():
    d = rules("Which companies increased revenue and profit between FY2025 and FY2026?")
    assert isinstance(d.plan, FilterPlan)
    assert {(c.metric, c.direction) for c in d.plan.conditions} == {
        ("revenue", "increase"),
        ("profit_after_tax", "increase"),
    }


def test_example_question_still_works():
    d = rules("Which companies increased profit but also took on more debt?")
    assert isinstance(d.plan, FilterPlan)
    assert [(c.metric, c.direction) for c in d.plan.conditions] == [
        ("profit_after_tax", "increase"),
        ("total_debt", "increase"),
    ]


# [24] consolidated / group figures are not covered
@pytest.mark.parametrize(
    "q", ["What was Lucky's consolidated revenue in FY2025?", "Lucky group-level profit FY2026"]
)
def test_consolidated_refused(q):
    d = rules(q)
    assert d.route == "unanswerable" and d.reason == "not_covered_basis"


# [25] out-of-scope modifiers of a covered metric
@pytest.mark.parametrize(
    "q",
    [
        "What was Kohat's profit before tax in FY2025?",
        "Lucky pre-tax profit FY2026",
        "Kohat's cost of sales in FY2025",
        "What were Lucky's current assets in FY2025?",
        "Kohat non-current assets FY2026",
        "fixed assets of Maple Leaf in FY2024",
        "Kohat short-term borrowings FY2026",
        "Lucky long-term loans in FY2025",
        "net debt of DG Khan in FY2026",
        "Kohat sales volume in FY2025",
        "Lucky's export sales FY2026",
        "Kohat local sales in FY2025",
        "Maple Leaf revenue per tonne in FY2025",
    ],
)
def test_out_of_scope_modifiers(q):
    d = rules(q)
    assert d.route == "unanswerable" and d.reason.startswith("not_covered_metric"), d


# [26] advice and forecasts
@pytest.mark.parametrize(
    "q",
    [
        "Should I buy Lucky Cement?",
        "Is Kohat a good investment?",
        "Which cement stock do you recommend?",
        "Should I invest in Maple Leaf given its debt?",
    ],
)
def test_advice_refused(q):
    d = rules(q)
    assert d.route == "unanswerable" and d.reason == "advice"


@pytest.mark.parametrize(
    "q",
    [
        "What will Lucky's revenue be next fiscal year?",
        "Kohat's projected profit for the coming year",
        "How much revenue do you expect Kohat to be making?",
        "Estimate Lucky's FY2027 revenue",
    ],
)
def test_forecast_refused(q):
    d = rules(q)
    assert d.route == "unanswerable" and d.reason == "forecast"


# Gaps found on the dev questions (tests use different wording from the questions themselves)
def test_first_order_word_decides():
    d = rules("Order every cement company by total assets in FY2024, largest to smallest")
    assert isinstance(d.plan, RankPlan) and d.plan.order == "desc" and d.plan.limit == 10


def test_capitalised_conjunction_is_not_a_ticker():
    d = rules("cash UP AND debt DOWN year on year: which companies?")
    assert isinstance(d.plan, FilterPlan)


def test_bare_fall_is_a_decrease():
    d = rules(
        "Which companies saw revenue rise while cash balances fall between FY2025 and FY2026?"
    )
    assert [(c.metric, c.direction) for c in d.plan.conditions] == [
        ("revenue", "increase"),
        ("cash", "decrease"),
    ]


def test_brought_down_over_the_period():
    d = rules("Which companies got their borrowings down over the three years?")
    assert isinstance(d.plan, FilterPlan)
    c = d.plan.conditions[0]
    assert (c.metric, c.direction, c.from_year, c.to_year) == ("total_debt", "decrease", 2024, 2026)


def test_pull_up_is_not_a_change():
    d = rules("Pull up Kohat's revenue and total assets for all years")
    assert isinstance(d.plan, FactsPlan) and d.plan.years == []
