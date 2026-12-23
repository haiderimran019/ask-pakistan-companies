"""QueryPlan: the only shape a numeric question can take. Every field is an enum or a bounded
number, so neither rules nor the LLM can express anything the SQL template doesn't support.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from apc.config import get_settings
from apc.manifest import load_companies

METRICS = ("revenue", "profit_after_tax", "total_debt", "total_assets", "cash")
YEARS = (2024, 2025, 2026)
LATEST_YEAR = max(YEARS)

Metric = Literal["revenue", "profit_after_tax", "total_debt", "total_assets", "cash"]
Year = Annotated[int, Field(ge=min(YEARS), le=max(YEARS))]
Direction = Literal["increase", "decrease"]


@lru_cache
def tickers() -> tuple[str, ...]:
    return tuple(sorted(load_companies(get_settings().companies_path)))


def _check_tickers(v: list[str]) -> list[str]:
    known = set(tickers())
    out = []
    for t in v:
        t = t.upper()
        if t not in known:
            raise ValueError(f"unknown ticker {t!r}")
        if t not in out:
            out.append(t)
    return out


class _Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FactsPlan(_Plan):
    """Values of some metrics for some companies and years (a lookup or a comparison)."""

    kind: Literal["facts"] = "facts"
    companies: list[str] = Field(default_factory=list, max_length=10)  # empty = all
    metrics: list[Metric] = Field(min_length=1, max_length=5)
    years: list[Year] = Field(default_factory=list, max_length=3)  # empty = all

    _tickers = field_validator("companies")(_check_tickers)


class RankPlan(_Plan):
    """Rank companies by a metric's value in `year`, or by its change from `from_year` to
    `year` (absolute or percent). `companies` limits the ranking to the ones named."""

    kind: Literal["rank"] = "rank"
    metric: Metric
    year: Year = LATEST_YEAR
    order: Literal["desc", "asc"] = "desc"
    limit: int = Field(default=1, ge=1, le=10)  # how many to name in the answer text
    companies: list[str] = Field(default_factory=list, max_length=10)  # empty = all
    measure: Literal["value", "change", "pct_change"] = "value"
    from_year: Year | None = None

    _tickers = field_validator("companies")(_check_tickers)

    @model_validator(mode="after")
    def _years(self) -> RankPlan:
        if self.measure == "value" and self.from_year is not None:
            raise ValueError("from_year only applies when ranking a change")
        if self.measure != "value" and (self.from_year is None or self.from_year >= self.year):
            raise ValueError("ranking a change needs from_year before year")
        return self


class ChangePlan(_Plan):
    """Change of one metric between two years, per company."""

    kind: Literal["change"] = "change"
    metric: Metric
    companies: list[str] = Field(default_factory=list, max_length=10)
    from_year: Year = LATEST_YEAR - 1
    to_year: Year = LATEST_YEAR

    _tickers = field_validator("companies")(_check_tickers)

    @model_validator(mode="after")
    def _ordered(self) -> ChangePlan:
        if self.from_year >= self.to_year:
            raise ValueError("from_year must be before to_year")
        return self


class Condition(_Plan):
    metric: Metric
    direction: Direction
    from_year: Year = LATEST_YEAR - 1
    to_year: Year = LATEST_YEAR

    @model_validator(mode="after")
    def _ordered(self) -> Condition:
        if self.from_year >= self.to_year:
            raise ValueError("from_year must be before to_year")
        return self


class FilterPlan(_Plan):
    """Companies where every condition holds, e.g. profit increased AND debt increased."""

    kind: Literal["change_filter"] = "change_filter"
    conditions: list[Condition] = Field(min_length=1, max_length=3)
    companies: list[str] = Field(default_factory=list, max_length=10)

    _tickers = field_validator("companies")(_check_tickers)


QueryPlan = Annotated[FactsPlan | RankPlan | ChangePlan | FilterPlan, Field(discriminator="kind")]


class PlanEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan: QueryPlan


def parse_plan(data: dict[str, Any]) -> FactsPlan | RankPlan | ChangePlan | FilterPlan:
    return PlanEnvelope.model_validate({"plan": data}).plan


def plan_scope(plan) -> tuple[list[str], list[str], list[int]]:
    """Tickers, metrics and years the SQL template must fetch for this plan."""
    companies = list(getattr(plan, "companies", []) or tickers())
    match plan:
        case FactsPlan():
            return companies, list(plan.metrics), list(plan.years or YEARS)
        case RankPlan():
            years = [plan.year] if plan.from_year is None else [plan.from_year, plan.year]
            return companies, [plan.metric], years
        case ChangePlan():
            return companies, [plan.metric], [plan.from_year, plan.to_year]
        case FilterPlan():
            metrics = sorted({c.metric for c in plan.conditions})
            years = sorted({y for c in plan.conditions for y in (c.from_year, c.to_year)})
            return companies, metrics, years
    raise TypeError(type(plan))
