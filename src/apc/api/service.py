"""The question-answering service behind the API. Answers are computed through the
read-only apc_reader role; only the query log and LLM ledger are written, through apc_api."""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from apc.config import Settings
from apc.llm.client import CallRecord
from apc.qa.compose import Answer, compose_numeric, compose_refusal
from apc.qa.compute import run
from apc.qa.facts import fetch_facts
from apc.qa.narrative import answer_narrative
from apc.qa.plan import plan_scope
from apc.qa.router import route

log = logging.getLogger(__name__)


class SharedLedger:
    """The Postgres ledger behind a lock: one autocommit connection shared by request threads,
    reconnecting if it drops."""

    def __init__(self, conninfo: str) -> None:
        self._conninfo = conninfo
        self._lock = threading.Lock()
        self._conn: psycopg.Connection | None = None

    def _c(self) -> psycopg.Connection:
        if self._conn is None or self._conn.closed:
            self._conn = psycopg.connect(self._conninfo, autocommit=True, connect_timeout=5)
        return self._conn

    def spent_today(self) -> Decimal:
        with self._lock:
            row = (
                self._c()
                .execute(
                    "SELECT coalesce(sum(cost_usd), 0) FROM ops.llm_call WHERE created_at >= "
                    "date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
                )
                .fetchone()
            )
        return Decimal(row[0])

    def record(self, call: CallRecord) -> None:
        with self._lock:
            self._c().execute(
                """INSERT INTO ops.llm_call (purpose, provider, model, tokens_in, tokens_out,
                       cost_usd, latency_ms, status, error, document_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    call.purpose,
                    call.provider,
                    call.model,
                    call.tokens_in,
                    call.tokens_out,
                    call.cost_usd,
                    call.latency_ms,
                    call.status,
                    call.error,
                    call.document_id,
                ),
            )

    def log_query(self, **row: Any) -> None:
        with self._lock:
            self._c().execute(
                """INSERT INTO ops.query_log (question, route, plan, status, latency_ms,
                       tokens_in, tokens_out, cost_usd, client_hash, error)
                   VALUES (%(question)s, %(route)s, %(plan)s, %(status)s, %(latency_ms)s,
                           %(tokens_in)s, %(tokens_out)s, %(cost_usd)s, %(client_hash)s,
                           %(error)s)""",
                row,
            )


@dataclass
class RequestLedger:
    """Per-request view of the shared ledger, so each query's tokens and cost are known."""

    base: Any
    calls: list[CallRecord] = field(default_factory=list)

    def spent_today(self) -> Decimal:
        return self.base.spent_today()

    def record(self, call: CallRecord) -> None:
        self.calls.append(call)
        self.base.record(call)


class QAService:
    """`llm_factory(ledger)` and `embedder_factory(ledger)` build clients bound to one
    request's ledger, so concurrent requests never share mutable state."""

    def __init__(
        self, settings: Settings, *, llm_factory=None, embedder_factory=None, ledger=None
    ) -> None:
        self.s = settings
        self.ledger = ledger
        self.llm_factory = llm_factory
        self.embedder_factory = embedder_factory

    @classmethod
    def from_settings(cls, s: Settings) -> QAService:
        from apc.llm.client import OpenAICompatibleClient
        from apc.llm.embeddings import EmbeddingClient

        llm_factory = None
        if s.llm_provider != "disabled":

            def llm_factory(ledger):
                return OpenAICompatibleClient.from_settings(s, ledger)

        def embedder_factory(ledger):
            return EmbeddingClient.from_settings(s, ledger)

        return cls(
            s,
            llm_factory=llm_factory,
            embedder_factory=embedder_factory,
            ledger=SharedLedger(s.writer_conninfo),
        )

    def reader(self) -> psycopg.Connection:
        return psycopg.connect(self.s.reader_conninfo, row_factory=dict_row, connect_timeout=5)

    def ask(self, question: str, client: str | None = None) -> Answer:
        return self.ask_measured(question, client)[0]

    def ask_measured(self, question: str, client: str | None = None) -> tuple[Answer, int, Decimal]:
        """Answer, latency in ms and LLM cost in USD for this one request (the evaluation
        runner needs the per-question numbers; the API only needs the answer)."""
        start = time.monotonic()
        req = RequestLedger(self.ledger) if self.ledger else None
        error = None
        try:
            answer = self._answer(question, req)
        except Exception as e:  # logged and turned into a safe error answer
            log.exception("ask failed")
            error = f"{type(e).__name__}: {e}"[:500]
            answer = Answer(
                route="numeric",
                status="error",
                reason="internal_error",
                text="Something went wrong answering this question. Please try again.",
            )
        latency = int((time.monotonic() - start) * 1000)
        calls = req.calls if req else []
        cost = sum((c.cost_usd for c in calls), Decimal(0))
        if self.ledger:
            try:
                self.ledger.log_query(
                    question=question[:2000],
                    route=answer.route,
                    plan=Jsonb(answer.plan) if answer.plan else None,
                    status=answer.status,
                    latency_ms=latency,
                    tokens_in=sum(c.tokens_in for c in calls),
                    tokens_out=sum(c.tokens_out for c in calls),
                    cost_usd=cost,
                    client_hash=client,
                    error=error,
                )
            except psycopg.Error:
                log.exception("could not write query log")
        return answer, latency, cost

    def _answer(self, question: str, req: RequestLedger | None) -> Answer:
        llm = self.llm_factory(req) if self.llm_factory else None
        try:
            return self._answer_with(question, llm, req)
        finally:
            if llm is not None and hasattr(llm, "close"):
                llm.close()

    def _answer_with(self, question: str, llm, req: RequestLedger | None) -> Answer:
        decision = route(question, llm)
        if decision.route == "unanswerable":
            return compose_refusal(decision.reason)
        if decision.route == "narrative":
            if llm is None or self.embedder_factory is None:
                return Answer(
                    route="narrative",
                    status="refused",
                    reason="llm_disabled",
                    text="Narrative questions need the language model, which is "
                    "turned off in this deployment.",
                )
            emb = self.embedder_factory(req)
            p = decision.parsed
            try:
                with self.reader() as conn:
                    return answer_narrative(
                        question,
                        conn=conn,
                        embedder=emb,
                        llm=llm,
                        tickers=p.companies if p else None,
                        years=p.years if p else None,
                        k=self.s.narrative_top_k,
                    )
            finally:
                if hasattr(emb, "close"):
                    emb.close()
        tickers, metrics, years = plan_scope(decision.plan)
        with self.reader() as conn:
            facts = fetch_facts(conn, tickers, metrics, years)
        answer = compose_numeric(run(decision.plan, facts), notes=decision.notes)
        if decision.method == "llm":
            answer.notes.append(
                "The question was interpreted by the language model; the "
                "figures come from validated facts only."
            )
        return answer

    # --- read models for the UI -------------------------------------------------------

    def companies(self) -> list[dict[str, Any]]:
        with self.reader() as conn:
            return conn.execute(
                """SELECT c.ticker, c.legal_name,
                          coalesce(array_agg(d.fiscal_year ORDER BY d.fiscal_year)
                                   FILTER (WHERE d.fiscal_year IS NOT NULL), '{}') AS years
                     FROM analytics.dim_company c
                     LEFT JOIN analytics.dim_document d USING (company_id)
                    GROUP BY c.ticker, c.legal_name ORDER BY c.ticker"""
            ).fetchall()

    def document(self, document_id: str) -> dict[str, Any] | None:
        with self.reader() as conn:
            return conn.execute(
                """SELECT document_id::text AS document_id, ticker, fiscal_year, object_key,
                          source_url, sha256, page_count
                     FROM analytics.dim_document WHERE document_id = %s""",
                (document_id,),
            ).fetchone()

    def health(self) -> dict[str, Any]:
        with self.reader() as conn:
            docs = conn.execute(
                """SELECT count(*) FILTER (WHERE status <> 'superseded') AS current,
                          count(DISTINCT company_id) FILTER (WHERE status <> 'superseded')
                              AS companies
                     FROM ops.source_document"""
            ).fetchone()
            failures = conn.execute(
                """SELECT stage, reason_code, count(*) AS open
                     FROM ops.quarantine WHERE resolved_at IS NULL
                    GROUP BY stage, reason_code ORDER BY stage, open DESC"""
            ).fetchall()
            facts = conn.execute(
                """SELECT count(*) FILTER (WHERE is_answerable) AS answerable, count(*) AS total
                     FROM analytics.mart_qa_facts
                    WHERE metric_code IN ('revenue', 'profit_after_tax', 'total_debt',
                                          'total_assets', 'cash')"""
            ).fetchone()
            queries = conn.execute(
                """SELECT count(*) AS n,
                          percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_ms) AS p50_ms,
                          percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_ms,
                          coalesce(sum(cost_usd), 0) AS cost_usd,
                          count(*) FILTER (WHERE status = 'refused') AS refused,
                          count(*) FILTER (WHERE status = 'error') AS errors
                     FROM ops.query_log WHERE created_at > now() - interval '7 days'"""
            ).fetchone()
        return {
            "documents": {
                "current": docs["current"],
                "companies": docs["companies"],
                "expected": 30,
            },
            "facts": {"answerable": facts["answerable"], "total": facts["total"], "target": 150},
            "open_failures": failures,
            "queries_7d": {
                "count": queries["n"],
                "p50_ms": _num(queries["p50_ms"]),
                "p95_ms": _num(queries["p95_ms"]),
                "cost_usd": str(queries["cost_usd"]),
                "refused": queries["refused"],
                "errors": queries["errors"],
            },
            "evaluation": {split: evaluation_summary(split) for split in ("dev", "heldout")},
        }


_EVAL_KEYS = {
    "facts": ("coverage", "extraction_accuracy", "citation_correctness"),
    "answers": (
        "route_accuracy",
        "plan_accuracy",
        "answer_accuracy",
        "refusal_accuracy",
        "false_refusal_rate",
    ),
}


def evaluation_summary(split: str, results_dir: Path | None = None) -> dict[str, Any] | None:
    """The committed baseline for a split, reduced to rates and counts. None if not run."""
    from apc.evaluation.gold import RESULTS_DIR

    path = (results_dir or RESULTS_DIR) / f"baseline-{split}.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    out: dict[str, Any] = {
        "run_at": report.get("run_at"),
        "git_sha": report.get("git_sha"),
        "gold_labelled": report.get("gold", {}).get("labelled"),
        "gold_target": report.get("gold", {}).get("target_facts"),
        "questions": report.get("answers", {}).get("questions"),
        "pending_gold": report.get("answers", {}).get("answer_unscorable_pending_gold"),
        "latency_ms": report.get("answers", {}).get("latency_ms"),
        "cost_usd": report.get("answers", {}).get("cost_usd"),
    }
    for section, keys in _EVAL_KEYS.items():
        for k in keys:
            rate = report.get(section, {}).get(k) or {}
            out[k] = {key: rate.get(key) for key in ("value", "hits", "total")}
    return out


def _num(v) -> float | None:
    return round(float(v), 1) if v is not None else None
