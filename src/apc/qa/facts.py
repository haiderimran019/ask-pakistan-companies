"""The one SQL template numeric answers come from. It runs as apc_reader (read-only session,
statement timeout), always filters to the unconsolidated basis, and takes only arrays of
enum values as parameters. Rows that aren't validated are fetched too, so the answer can say
*why* a value is missing instead of silently leaving it out."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

FACTS_SQL = """
SELECT ticker, company, fiscal_year, period_end, metric_code, metric_name, value_pkr,
       currency, is_answerable, restated_flag, restatement_pending, restated_value_pkr,
       restated_citations,
       citations, source_url,
       document_id::text AS document_id
  FROM analytics.mart_qa_facts
 WHERE basis = 'unconsolidated'
   AND ticker = ANY(%(tickers)s)
   AND metric_code = ANY(%(metrics)s)
   AND fiscal_year = ANY(%(years)s)
 ORDER BY ticker, metric_code, fiscal_year
"""

COMPANIES_SQL = "SELECT ticker, legal_name FROM analytics.dim_company ORDER BY ticker"


@dataclass(frozen=True)
class Fact:
    ticker: str
    company: str
    fiscal_year: int
    metric: str
    metric_name: str
    value_pkr: Decimal
    currency: str
    is_answerable: bool
    restated_flag: bool
    restated_value_pkr: Decimal | None
    citations: tuple[dict[str, Any], ...]
    restated_citations: tuple[dict[str, Any], ...]
    source_url: str | None
    document_id: str | None = None
    period_end: Any = None
    restatement_pending: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


def fetch_facts(conn, tickers: list[str], metrics: list[str], years: list[int]) -> list[Fact]:
    rows = conn.execute(
        FACTS_SQL, {"tickers": tickers, "metrics": metrics, "years": years}
    ).fetchall()
    return [
        Fact(
            ticker=r["ticker"],
            company=r["company"],
            fiscal_year=r["fiscal_year"],
            metric=r["metric_code"],
            metric_name=r["metric_name"] or r["metric_code"],
            value_pkr=Decimal(r["value_pkr"]),
            currency=r["currency"] or "PKR",
            is_answerable=bool(r["is_answerable"]),
            restated_flag=bool(r["restated_flag"]),
            restated_value_pkr=(
                Decimal(r["restated_value_pkr"]) if r["restated_value_pkr"] is not None else None
            ),
            citations=tuple(r["citations"] or ()),
            restated_citations=tuple(r["restated_citations"] or ()),
            source_url=r["source_url"],
            document_id=r["document_id"],
            period_end=r["period_end"],
            restatement_pending=bool(r["restatement_pending"]),
        )
        for r in rows
    ]


def company_names(conn) -> dict[str, str]:
    return {r["ticker"]: r["legal_name"] for r in conn.execute(COMPANIES_SQL).fetchall()}
