"""Evaluation metrics. Pure functions over gold labels, pipeline facts and answers, so they
can be unit-tested without a database. Nothing here prints predicted values."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from apc.evaluation.gold import EvalQuestion, GoldFact
from apc.qa.compose import Answer, compose_numeric
from apc.qa.compute import run
from apc.qa.facts import Fact
from apc.qa.plan import YEARS, parse_plan, tickers

TOLERANCE = Decimal("0.5")  # rupees: values are exact integers after unit scaling


@dataclass
class Rate:
    hits: int = 0
    total: int = 0

    def add(self, ok: bool) -> None:
        self.total += 1
        self.hits += int(ok)

    @property
    def value(self) -> float | None:
        return round(self.hits / self.total, 4) if self.total else None

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, "hits": self.hits, "total": self.total}


# --- facts ------------------------------------------------------------------------------


@dataclass
class FactMetrics:
    labelled: int = 0
    coverage: Rate = field(default_factory=Rate)  # answerable / all target facts
    extraction_accuracy: Rate = field(default_factory=Rate)  # correct / labelled facts
    citation_correctness: Rate = field(default_factory=Rate)  # right page / correct facts
    errors: list[dict[str, Any]] = field(default_factory=list)  # keys only, never values

    def as_dict(self) -> dict[str, Any]:
        return {
            "labelled": self.labelled,
            "coverage": self.coverage.as_dict(),
            "extraction_accuracy": self.extraction_accuracy.as_dict(),
            "citation_correctness": self.citation_correctness.as_dict(),
            "errors": self.errors,
        }


def fact_metrics(gold: list[GoldFact], predicted: list[Fact]) -> FactMetrics:
    """Extraction accuracy counts a labelled fact as correct only if the pipeline has a
    validated value within half a rupee. Missing or unvalidated counts as wrong."""
    by_key = {(f.ticker, f.metric, f.fiscal_year): f for f in predicted}
    m = FactMetrics()
    for g in gold:
        p = by_key.get((g.ticker, g.metric, g.fiscal_year))
        answerable = p is not None and p.is_answerable
        m.coverage.add(answerable)
        if not g.labelled:
            continue
        m.labelled += 1
        correct = answerable and abs(p.value_pkr - g.value_pkr) <= TOLERANCE
        m.extraction_accuracy.add(correct)
        key = {"ticker": g.ticker, "metric": g.metric, "fiscal_year": g.fiscal_year}
        if not correct:
            m.errors.append({**key, "kind": "missing" if not answerable else "value_mismatch"})
            continue
        if g.pdf_page is not None:
            pages = {c.get("page_no") for c in p.citations}
            # total debt cites its four components, which can sit on different pages (leases
            # are often in a note); the labelled page must be among them. Any other metric
            # is one printed cell and must cite exactly the labelled page.
            ok = g.pdf_page in pages if g.metric == "total_debt" else pages == {g.pdf_page}
            m.citation_correctness.add(ok)
            if not ok:
                m.errors.append({**key, "kind": "wrong_page"})
    return m


# --- answers ----------------------------------------------------------------------------


def signature(answer: Answer, plan_kind: str, limit: int | None = None) -> Any:
    """What a correct answer must contain, independent of wording."""
    if answer.table is None:
        return None
    rows = answer.table.rows
    if plan_kind == "facts":
        return {
            (r.ticker, k): c.value_pkr for r in rows for k, c in r.cells.items() if c.status == "ok"
        }
    if plan_kind == "rank":
        if rows and "change" in rows[0].cells:  # ranked by change: the change column decides
            ranked = [
                (r.ticker, r.cells["change"].value_pkr)
                for r in rows
                if r.cells["change"].value_pkr is not None
            ]
        else:
            ranked = [
                (r.ticker, next(iter(r.cells.values())).value_pkr)
                for r in rows
                if next(iter(r.cells.values())).status == "ok"
            ]
        return ranked[: limit or 1]
    if plan_kind == "change":
        return {
            r.ticker: r.cells["change"].value_pkr
            for r in rows
            if r.cells["change"].value_pkr is not None
        }
    if plan_kind == "change_filter":
        return sorted(r.ticker for r in rows if r.cells["match"].display == "yes")
    raise ValueError(plan_kind)


def normalise_plan(plan: dict[str, Any] | None) -> dict[str, Any] | None:
    """A plan in canonical form, so equivalent plans compare equal: all three years and all
    ten companies are the same as [] (meaning "all"), and list order is ignored where order
    does not change the answer (it does for rank order, not for which companies are named)."""
    if plan is None:
        return None
    d = parse_plan(plan).model_dump()
    every = {"years": set(YEARS), "companies": set(tickers())}
    for key, full in every.items():
        if key in d:
            d[key] = [] if set(d[key]) == full else sorted(d[key])
    if "metrics" in d:
        d["metrics"] = sorted(d["metrics"])
    if "conditions" in d:
        d["conditions"] = sorted(d["conditions"], key=lambda c: (c["metric"], c["direction"]))
    return d


def _same(a: Any, b: Any) -> bool:
    """Signatures equal, with numeric strings compared as Decimals within tolerance."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, tuple) and isinstance(b, tuple):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, str) and isinstance(b, str):
        try:
            return abs(Decimal(a) - Decimal(b)) <= TOLERANCE
        except ArithmeticError:
            return a == b
    return a == b


def expected_answer(q: EvalQuestion, gold_facts: list[Fact]) -> tuple[Answer, bool]:
    """The answer the expected plan gives over gold labels, and whether every value it needs
    is labelled (unlabelled questions are reported as unscorable, not as wrong)."""
    plan = parse_plan(q.expected_plan)
    result = run(plan, gold_facts)
    return compose_numeric(result), not result.missing


@dataclass
class QuestionOutcome:
    id: str
    split: str
    category: str
    route_ok: bool
    plan_ok: bool | None  # None when the question expects no plan
    refused: bool
    should_refuse: bool
    answer_ok: bool | None  # None = not scorable (gold incomplete, or not numeric)
    latency_ms: int
    cost_usd: Decimal
    status: str


def score_question(
    q: EvalQuestion, answer: Answer, latency_ms: int, cost: Decimal, gold_facts: list[Fact]
) -> QuestionOutcome:
    should_refuse = q.expected_route == "unanswerable"
    refused = answer.route == "unanswerable" or (
        answer.route != "numeric" and answer.status == "refused"
    )
    route_ok = answer.route == q.expected_route
    plan_ok = None
    if q.expected_plan:
        plan_ok = answer.plan is not None and normalise_plan(answer.plan) == normalise_plan(
            q.expected_plan
        )
    answer_ok = None
    if q.expected_route == "numeric" and q.expected_plan:
        expected, scorable = expected_answer(q, gold_facts)
        if scorable:
            kind = q.expected_plan["kind"]
            limit = q.expected_plan.get("limit")
            got = signature(answer, kind, limit) if answer.route == "numeric" else None
            want = signature(expected, kind, limit)
            answer_ok = got is not None and _same(got, want)
    return QuestionOutcome(
        q.id,
        q.split,
        q.category,
        route_ok,
        plan_ok,
        refused,
        should_refuse,
        answer_ok,
        latency_ms,
        cost,
        answer.status,
    )


def answer_metrics(outcomes: list[QuestionOutcome]) -> dict[str, Any]:
    route, plan, answer, refusal = Rate(), Rate(), Rate(), Rate()
    false_refusals = Rate()
    for o in outcomes:
        route.add(o.route_ok)
        if o.plan_ok is not None:
            plan.add(o.plan_ok)
        if o.answer_ok is not None:
            answer.add(o.answer_ok)
        if o.should_refuse:
            refusal.add(o.refused)
        else:
            false_refusals.add(o.refused and o.category != "narrative")
    latencies = sorted(o.latency_ms for o in outcomes)
    unscorable = sum(
        1
        for o in outcomes
        if o.category not in ("narrative", "unanswerable") and o.answer_ok is None
    )
    return {
        "questions": len(outcomes),
        "route_accuracy": route.as_dict(),
        "plan_accuracy": plan.as_dict(),
        "answer_accuracy": answer.as_dict(),
        "answer_unscorable_pending_gold": unscorable,
        "refusal_accuracy": refusal.as_dict(),
        "false_refusal_rate": false_refusals.as_dict(),
        "latency_ms": {
            "p50": _pct(latencies, 50),
            "p95": _pct(latencies, 95),
        },
        "cost_usd": {
            "total": str(sum((o.cost_usd for o in outcomes), Decimal(0))),
            "per_question": str(
                (sum((o.cost_usd for o in outcomes), Decimal(0)) / len(outcomes)).quantize(
                    Decimal("0.000001")
                )
            )
            if outcomes
            else "0",
        },
        "by_question": [
            {
                "id": o.id,
                "category": o.category,
                "route_ok": o.route_ok,
                "plan_ok": o.plan_ok,
                "answer_ok": o.answer_ok,
                "refused": o.refused,
                "status": o.status,
                "latency_ms": o.latency_ms,
            }
            for o in outcomes
        ],
    }


def _pct(values: list[int], p: int) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return float(values[0])
    return round(statistics.quantiles(values, n=100, method="inclusive")[p - 1], 1)
