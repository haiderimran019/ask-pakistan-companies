"""Evaluation code: metrics, held-out guard and runner. All values are synthetic; nothing
here reads or prints the real gold labels or predictions."""

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from apc.evaluation import runner
from apc.evaluation.gold import EvalQuestion, GoldFact, gold_as_facts, load_questions
from apc.evaluation.metrics import (
    answer_metrics,
    fact_metrics,
    normalise_plan,
    score_question,
)
from apc.qa.compose import Answer, compose_numeric, compose_refusal
from apc.qa.compute import run
from apc.qa.facts import Fact
from apc.qa.plan import YEARS, parse_plan, tickers


def gold(t, m, y, v=None, page=None, split="dev"):
    return GoldFact(t, y, m, split, Decimal(v) if v is not None else None, page, "")


def pred(t, m, y, v, pages=(10,), ok=True):
    return Fact(
        ticker=t,
        company=t,
        fiscal_year=y,
        metric=m,
        metric_name=m,
        value_pkr=Decimal(v),
        currency="PKR",
        is_answerable=ok,
        restated_flag=False,
        restated_value_pkr=None,
        citations=tuple({"page_no": p} for p in pages),
        restated_citations=(),
        source_url=None,
    )


def q(id_, route, plan=None, reason=None, category="facts", split="dev"):
    return EvalQuestion(id_, "question text", category, split, route, plan, reason)


# --- facts -------------------------------------------------------------------------------


def test_coverage_is_measurable_with_blank_labels():
    m = fact_metrics(
        [gold("KOHC", "cash", 2026), gold("KOHC", "revenue", 2026)],
        [pred("KOHC", "cash", 2026, "5"), pred("KOHC", "revenue", 2026, "9", ok=False)],
    )
    assert m.coverage.as_dict() == {"value": 0.5, "hits": 1, "total": 2}
    assert m.labelled == 0 and m.extraction_accuracy.value is None


def test_extraction_and_citation_scoring_and_errors_hold_no_values():
    g = [
        gold("KOHC", "cash", 2026, "100", page=10),
        gold("KOHC", "revenue", 2026, "200", page=11),
        gold("KOHC", "total_assets", 2026, "300", page=12),
        gold("KOHC", "total_debt", 2026, "400", page=12),
    ]
    p = [
        pred("KOHC", "cash", 2026, "100.4", pages=(10,)),  # correct, right page
        pred("KOHC", "revenue", 2026, "200", pages=(99,)),  # correct, wrong page
        pred("KOHC", "total_assets", 2026, "301", pages=(12,)),  # wrong value
        pred("KOHC", "total_debt", 2026, "400", pages=(12, 40)),
    ]  # debt: page among cited
    m = fact_metrics(g, p)
    assert m.extraction_accuracy.as_dict() == {"value": 0.75, "hits": 3, "total": 4}
    assert m.citation_correctness.as_dict() == {"value": 0.6667, "hits": 2, "total": 3}
    kinds = {(e["metric"], e["kind"]) for e in m.errors}
    assert kinds == {("revenue", "wrong_page"), ("total_assets", "value_mismatch")}
    assert all(set(e) == {"ticker", "metric", "fiscal_year", "kind"} for e in m.errors)


# --- plans and answers -------------------------------------------------------------------


def test_normalised_plans_treat_all_years_and_all_companies_as_empty():
    a = {"kind": "facts", "companies": ["CHCC"], "metrics": ["cash"], "years": list(YEARS)}
    b = {"kind": "facts", "companies": ["CHCC"], "metrics": ["cash"], "years": []}
    assert normalise_plan(a) == normalise_plan(b)
    c = {
        "kind": "change",
        "metric": "cash",
        "companies": sorted(tickers()),
        "from_year": 2025,
        "to_year": 2026,
    }
    d = {"kind": "change", "metric": "cash", "companies": [], "from_year": 2025, "to_year": 2026}
    assert normalise_plan(c) == normalise_plan(d)
    e = {
        "kind": "facts",
        "companies": ["LUCK", "KOHC"],
        "metrics": ["cash", "revenue"],
        "years": [2025],
    }
    f = {
        "kind": "facts",
        "companies": ["KOHC", "LUCK"],
        "metrics": ["revenue", "cash"],
        "years": [2025],
    }
    assert normalise_plan(e) == normalise_plan(f)


def test_numeric_answer_is_scored_against_gold_through_the_same_compute():
    plan = {
        "kind": "rank",
        "metric": "cash",
        "year": 2026,
        "order": "desc",
        "limit": 1,
        "companies": ["KOHC", "LUCK"],
    }
    labels = [gold("KOHC", "cash", 2026, "5"), gold("LUCK", "cash", 2026, "9")]
    right = compose_numeric(
        run(parse_plan(plan), [pred("KOHC", "cash", 2026, "5"), pred("LUCK", "cash", 2026, "9")])
    )
    wrong = compose_numeric(
        run(parse_plan(plan), [pred("KOHC", "cash", 2026, "50"), pred("LUCK", "cash", 2026, "9")])
    )
    question = q("Q1", "numeric", plan, category="rank")
    ok = score_question(question, right, 10, Decimal(0), gold_as_facts(labels))
    bad = score_question(question, wrong, 10, Decimal(0), gold_as_facts(labels))
    assert ok.plan_ok and ok.answer_ok is True and bad.answer_ok is False


def test_unlabelled_question_is_unscorable_not_wrong():
    plan = {"kind": "facts", "companies": ["KOHC"], "metrics": ["cash"], "years": [2026]}
    a = compose_numeric(run(parse_plan(plan), [pred("KOHC", "cash", 2026, "5")]))
    o = score_question(q("Q1", "numeric", plan), a, 10, Decimal(0), [])
    assert o.answer_ok is None and o.plan_ok is True


def test_refusal_and_false_refusal_rates():
    refusal = compose_refusal("advice")
    outcomes = [
        score_question(
            q("U1", "unanswerable", reason="advice", category="unanswerable"),
            refusal,
            5,
            Decimal(0),
            [],
        ),
        score_question(
            q(
                "N1",
                "numeric",
                {"kind": "facts", "companies": ["KOHC"], "metrics": ["cash"], "years": [2026]},
            ),
            refusal,
            7,
            Decimal("0.001"),
            [],
        ),
    ]
    m = answer_metrics(outcomes)
    assert m["refusal_accuracy"]["value"] == 1.0
    assert m["false_refusal_rate"]["value"] == 1.0
    assert m["latency_ms"] == {"p50": 6.0, "p95": 6.9}
    assert m["cost_usd"]["total"] == "0.001"


# --- question file -------------------------------------------------------------------------


def test_question_file_is_valid_and_balanced():
    qs = load_questions()
    assert len(qs) == 50 and len({x.id for x in qs}) == 50
    assert {x.split for x in qs} == {"dev", "heldout"}
    assert sum(x.expected_route == "unanswerable" for x in qs) >= 10
    for x in qs:
        if x.expected_route == "numeric":
            parse_plan(x.expected_plan)
        else:
            assert x.expected_plan is None


# --- held-out guard and runner -------------------------------------------------------------


def test_heldout_needs_final_and_a_reason_to_repeat(tmp_path):
    log = tmp_path / "heldout_log.jsonl"
    with pytest.raises(runner.HeldoutGuardError):
        runner.check_heldout(final=False, again=None, log=log)
    assert runner.check_heldout(final=True, again=None, log=log) == "first final run"
    log.write_text(json.dumps({"run_at": "t", "git_sha": "abc"}) + "\n")
    with pytest.raises(runner.HeldoutGuardError):
        runner.check_heldout(final=True, again=None, log=log)
    assert runner.check_heldout(final=True, again="fixed a scorer bug", log=log) == (
        "fixed a scorer bug"
    )


class FakeService:
    def __init__(self):
        self.asked = []

    def ask_measured(self, question, client=None):
        self.asked.append(client)
        return compose_refusal("advice"), 12, Decimal("0")


def test_run_eval_writes_reports_without_predicted_values(tmp_path, monkeypatch):
    hidden = "987654321"  # synthetic predicted value: must never appear in a report
    monkeypatch.setattr(runner, "load_split", lambda: {"dev": ["KOHC"], "heldout": ["PIOC"]})
    monkeypatch.setattr(
        runner,
        "load_gold",
        lambda: [gold("KOHC", "cash", 2026, "5", 10), gold("PIOC", "cash", 2026, split="heldout")],
    )
    monkeypatch.setattr(
        runner,
        "load_questions",
        lambda: [
            q("Q1", "unanswerable", reason="advice", category="unanswerable"),
            q("Q2", "unanswerable", reason="advice", category="unanswerable", split="heldout"),
        ],
    )
    monkeypatch.setattr(
        runner, "predicted_facts", lambda service, t: [pred("KOHC", "cash", 2026, hidden)]
    )
    svc = FakeService()
    now = datetime(2026, 12, 23, tzinfo=UTC)
    rep = runner.run_eval("dev", service=svc, results_dir=tmp_path, save_baseline=True, now=now)
    assert rep["answers"]["questions"] == 1 and svc.asked == ["eval"]
    assert rep["facts"]["extraction_accuracy"]["value"] == 0.0
    files = [*(tmp_path / "runs").glob("dev-*.json"), tmp_path / "baseline-dev.json"]
    for f in files:
        assert hidden not in f.read_text()

    with pytest.raises(runner.HeldoutGuardError):
        runner.run_eval("heldout", service=svc, results_dir=tmp_path, now=now)
    runner.run_eval("heldout", service=svc, results_dir=tmp_path, final=True, now=now)
    log = (tmp_path / "heldout_log.jsonl").read_text().splitlines()
    assert len(log) == 1 and json.loads(log[0])["reason"] == "first final run"
    with pytest.raises(runner.HeldoutGuardError):
        runner.run_eval("heldout", service=svc, results_dir=tmp_path, final=True, now=now)


def test_answer_type_is_reused():
    assert Answer  # the runner scores the API's own Answer model
