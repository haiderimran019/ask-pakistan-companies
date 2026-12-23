"""Deterministic arithmetic over fetched facts. No LLM touches numbers: every value in an
answer is either a validated fact or computed here from validated facts with Decimal."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from apc.qa.facts import Fact
from apc.qa.plan import ChangePlan, FactsPlan, FilterPlan, RankPlan, plan_scope

MissingReason = Literal["not_extracted", "not_validated"]


@dataclass(frozen=True)
class Cell:
    ticker: str
    metric: str
    fiscal_year: int
    fact: Fact | None
    missing: MissingReason | None = None

    @property
    def value(self) -> Decimal | None:
        return self.fact.value_pkr if self.fact and self.missing is None else None


@dataclass(frozen=True)
class ChangeRow:
    ticker: str
    metric: str
    start: Cell
    end: Cell

    @property
    def delta(self) -> Decimal | None:
        if self.start.value is None or self.end.value is None:
            return None
        return self.end.value - self.start.value

    @property
    def pct(self) -> Decimal | None:
        d = self.delta
        if d is None or self.start.value == 0:
            return None
        return d / abs(self.start.value) * 100


@dataclass
class Result:
    plan: FactsPlan | RankPlan | ChangePlan | FilterPlan
    cells: list[Cell] = field(default_factory=list)
    ranking: list[Cell] = field(default_factory=list)
    changes: list[ChangeRow] = field(default_factory=list)
    matches: list[str] = field(default_factory=list)  # tickers meeting every condition
    undetermined: list[str] = field(default_factory=list)  # tickers lacking data to decide

    @property
    def missing(self) -> list[Cell]:
        seen, out = set(), []
        for c in [*self.cells, *self.ranking]:
            key = (c.ticker, c.metric, c.fiscal_year)
            if c.missing and key not in seen:
                seen.add(key)
                out.append(c)
        for ch in self.changes:
            for c in (ch.start, ch.end):
                key = (c.ticker, c.metric, c.fiscal_year)
                if c.missing and key not in seen:
                    seen.add(key)
                    out.append(c)
        return out


def _index(facts: list[Fact]) -> dict[tuple[str, str, int], Fact]:
    return {(f.ticker, f.metric, f.fiscal_year): f for f in facts}


def _cell(idx, ticker: str, metric: str, year: int) -> Cell:
    f = idx.get((ticker, metric, year))
    if f is None:
        return Cell(ticker, metric, year, None, "not_extracted")
    if not f.is_answerable:
        return Cell(ticker, metric, year, f, "not_validated")
    return Cell(ticker, metric, year, f)


def run(plan, facts: list[Fact]) -> Result:
    idx = _index(facts)
    companies, metrics, years = plan_scope(plan)
    res = Result(plan)
    match plan:
        case FactsPlan():
            res.cells = [
                _cell(idx, t, m, y) for t in companies for m in metrics for y in sorted(years)
            ]
        case RankPlan() if plan.measure == "value":
            cells = [_cell(idx, t, plan.metric, plan.year) for t in companies]
            have = [c for c in cells if c.value is not None]
            sign = -1 if plan.order == "desc" else 1  # ties break alphabetically
            have.sort(key=lambda c: (sign * c.value, c.ticker))
            res.ranking = have + [c for c in cells if c.value is None]
        case RankPlan():
            rows = [
                ChangeRow(
                    t,
                    plan.metric,
                    _cell(idx, t, plan.metric, plan.from_year),
                    _cell(idx, t, plan.metric, plan.year),
                )
                for t in companies
            ]

            def score(r: ChangeRow) -> Decimal | None:
                return r.delta if plan.measure == "change" else r.pct

            have = [r for r in rows if score(r) is not None]
            sign = -1 if plan.order == "desc" else 1
            have.sort(key=lambda r: (sign * score(r), r.ticker))
            res.changes = have + [r for r in rows if score(r) is None]
        case ChangePlan():
            res.changes = [
                ChangeRow(
                    t,
                    plan.metric,
                    _cell(idx, t, plan.metric, plan.from_year),
                    _cell(idx, t, plan.metric, plan.to_year),
                )
                for t in companies
            ]
        case FilterPlan():
            for t in companies:
                rows = [
                    ChangeRow(
                        t,
                        c.metric,
                        _cell(idx, t, c.metric, c.from_year),
                        _cell(idx, t, c.metric, c.to_year),
                    )
                    for c in plan.conditions
                ]
                res.changes.extend(rows)
                if any(r.delta is None for r in rows):
                    res.undetermined.append(t)
                elif all(
                    (r.delta > 0) if c.direction == "increase" else (r.delta < 0)
                    for r, c in zip(rows, plan.conditions, strict=True)
                ):
                    res.matches.append(t)
    return res
