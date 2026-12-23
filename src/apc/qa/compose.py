"""Turn a computed Result into the answer the user sees. Deterministic templates only: every
number in the text comes from a validated fact (or Decimal arithmetic on validated facts) and
carries a citation id pointing at a page and bounding box. Missing, unvalidated and restated
figures are always disclosed, never smoothed over."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, Field

from apc.config import get_settings
from apc.manifest import load_companies
from apc.qa.compute import Cell, ChangeRow, Result
from apc.qa.plan import YEARS, ChangePlan, FactsPlan, FilterPlan, RankPlan

METRIC_LABEL = {
    "revenue": "revenue",
    "profit_after_tax": "profit after tax",
    "total_debt": "total debt",
    "total_assets": "total assets",
    "cash": "cash and bank balances",
}
MISSING_LABEL = {
    "not_extracted": "not available",
    "not_validated": "pending review",
}

Status = Literal["answered", "partial", "refused", "error"]


class Citation(BaseModel):
    id: str
    kind: Literal["fact", "restated", "narrative"]
    document_id: str | None
    page_no: int | None
    bbox: list[float] | None = None
    raw_text: str | None = None
    label: str | None = None
    ticker: str | None = None
    fiscal_year: int | None = None
    metric: str | None = None
    source_url: str | None = None
    excerpt: str | None = None


class TableCell(BaseModel):
    value_pkr: str | None = None  # exact Decimal as a string; floats would lose precision
    display: str
    status: Literal["ok", "not_extracted", "not_validated", "computed"]
    citation_ids: list[str] = Field(default_factory=list)


class TableRow(BaseModel):
    ticker: str
    company: str
    cells: dict[str, TableCell]


class Column(BaseModel):
    key: str
    label: str


class Table(BaseModel):
    columns: list[Column]
    rows: list[TableRow]


class Answer(BaseModel):
    route: Literal["numeric", "narrative", "unanswerable", "rejected"]
    status: Status
    text: str
    table: Table | None = None
    citations: list[Citation] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    plan: dict[str, Any] | None = None
    reason: str | None = None


@lru_cache
def company_name(ticker: str) -> str:
    companies = load_companies(get_settings().companies_path)
    return companies[ticker].legal_name if ticker in companies else ticker


def short_name(ticker: str) -> str:
    return company_name(ticker).replace(" Limited", "").replace(" Company", "")


def _round(v: Decimal, places: int) -> Decimal:
    return v.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def money(value: Decimal) -> str:
    """PKR 12.35 bn / PKR 412.6 mn / PKR 18,250. Sign kept, rounding for display only."""
    sign = "-" if value < 0 else ""
    v = abs(value)
    if v >= Decimal("1e9"):
        return f"{sign}PKR {_round(v / Decimal('1e9'), 2):,.2f} bn"
    if v >= Decimal("1e6"):
        return f"{sign}PKR {_round(v / Decimal('1e6'), 1):,.1f} mn"
    return f"{sign}PKR {_round(v, 0):,.0f}"


def pct(value: Decimal) -> str:
    return f"{_round(value, 1):+.1f}%"


class _Cites:
    """Hands out c1, c2, ... in order of first use, one per printed cell."""

    def __init__(self) -> None:
        self.items: list[Citation] = []
        self._by_key: dict[tuple, str] = {}

    def for_cell(self, cell: Cell) -> list[str]:
        if cell.fact is None or cell.missing:
            return []
        return [self._add(c, "fact", cell) for c in cell.fact.citations]

    def for_restated(self, cell: Cell) -> list[str]:
        if cell.fact is None or not cell.fact.restated_flag:
            return []
        return [self._add(c, "restated", cell) for c in cell.fact.restated_citations]

    def _add(self, c: dict[str, Any], kind: str, cell: Cell) -> str:
        key = (
            kind,
            c.get("candidate_id"),
            c.get("document_id"),
            c.get("page_no"),
            c.get("raw_text"),
        )
        if key in self._by_key:
            return self._by_key[key]
        cid = f"c{len(self.items) + 1}"
        bbox = c.get("bbox")
        self.items.append(
            Citation(
                id=cid,
                kind=kind,
                document_id=c.get("document_id"),
                page_no=c.get("page_no"),
                bbox=bbox if bbox and all(x is not None for x in bbox) else None,
                raw_text=c.get("raw_text"),
                label=c.get("raw_label"),
                ticker=cell.ticker,
                fiscal_year=cell.fiscal_year,
                metric=c.get("component") or cell.metric,
                source_url=cell.fact.source_url if cell.fact else None,
            )
        )
        self._by_key[key] = cid
        return cid


def _ref(ids: list[str]) -> str:
    return "".join(f" [{i}]" for i in ids)


def _table_cell(cell: Cell, cites: _Cites) -> TableCell:
    if cell.missing:
        return TableCell(display=MISSING_LABEL[cell.missing], status=cell.missing)
    return TableCell(
        value_pkr=str(cell.value),
        display=money(cell.value),
        status="ok",
        citation_ids=cites.for_cell(cell),
    )


def _missing_notes(res: Result) -> list[str]:
    groups: dict[str, list[str]] = {"not_extracted": [], "not_validated": []}
    for c in res.missing:
        groups[c.missing].append(
            f"{short_name(c.ticker)} {METRIC_LABEL[c.metric]} FY{c.fiscal_year}"
        )
    notes = []
    if groups["not_extracted"]:
        notes.append("No figure was extracted for: " + "; ".join(groups["not_extracted"]) + ".")
    if groups["not_validated"]:
        notes.append(
            "Extracted but not yet validated (pending review), so not used: "
            + "; ".join(groups["not_validated"])
            + "."
        )
    return notes


def _restated_notes(cells: list[Cell], cites: _Cites) -> list[str]:
    notes, seen = [], set()
    for c in cells:
        if c.value is None or not (c.fact.restated_flag or c.fact.restatement_pending):
            continue
        key = (c.ticker, c.metric, c.fiscal_year)
        if key in seen:
            continue
        seen.add(key)
        if not c.fact.restated_flag:  # differs, but the later figure isn't validated yet
            notes.append(
                f"The FY{c.fiscal_year + 1} report may print a different FY{c.fiscal_year} "
                f"{METRIC_LABEL[c.metric]} for {short_name(c.ticker)}; that figure is pending "
                f"review, so the one shown is from the FY{c.fiscal_year} report."
            )
            continue
        ids = cites.for_restated(c)
        notes.append(
            f"{short_name(c.ticker)}'s FY{c.fiscal_year} {METRIC_LABEL[c.metric]} was printed "
            f"as {money(c.fact.restated_value_pkr)} in the FY{c.fiscal_year + 1} report"
            f"{_ref(ids)}; the figure shown is the one in the FY{c.fiscal_year} report."
        )
    return notes


def _status(answered: int, total: int) -> Status:
    if answered == 0:
        return "refused"
    return "answered" if answered == total else "partial"


def compose_numeric(res: Result, notes: list[str] | None = None) -> Answer:
    cites = _Cites()
    plan = res.plan
    notes = list(notes or [])
    match plan:
        case FactsPlan():
            text, table, answered, total, cells = _facts(res, cites)
        case RankPlan():
            text, table, answered, total, cells = _rank(res, cites)
        case ChangePlan():
            text, table, answered, total, cells = _change(res, cites)
        case FilterPlan():
            text, table, answered, total, cells = _filter(res, cites)
        case _:
            raise TypeError(type(plan))
    notes += _restated_notes(cells, cites) + _missing_notes(res)
    status = _status(answered, total)
    if status == "refused":
        text = "No validated figures are available for this question yet. " + text
    return Answer(
        route="numeric",
        status=status,
        text=text.strip(),
        table=table,
        citations=cites.items,
        notes=notes,
        plan=plan.model_dump(),
    )


def _facts(res: Result, cites: _Cites):
    plan: FactsPlan = res.plan
    years = sorted(plan.years or YEARS)
    multi_metric = len(plan.metrics) > 1
    columns = [
        Column(
            key=f"{m}:{y}",
            label=(f"{METRIC_LABEL[m].capitalize()} FY{y}" if multi_metric else f"FY{y}"),
        )
        for m in plan.metrics
        for y in years
    ]
    rows: dict[str, TableRow] = {}
    sentences = []
    for c in res.cells:
        row = rows.setdefault(
            c.ticker, TableRow(ticker=c.ticker, company=company_name(c.ticker), cells={})
        )
        tc = _table_cell(c, cites)
        row.cells[f"{c.metric}:{c.fiscal_year}"] = tc
        if c.value is not None and len(res.cells) <= 6:
            sentences.append(
                f"{short_name(c.ticker)}'s {METRIC_LABEL[c.metric]} for "
                f"FY{c.fiscal_year} was {tc.display}{_ref(tc.citation_ids)}."
            )
    answered = sum(c.value is not None for c in res.cells)
    if len(res.cells) > 6 and answered:
        sentences.append(
            f"{answered} of {len(res.cells)} requested figures are available; see the table."
        )
    return (
        " ".join(sentences),
        Table(columns=columns, rows=list(rows.values())),
        answered,
        len(res.cells),
        res.cells,
    )


def _rank(res: Result, cites: _Cites):
    plan: RankPlan = res.plan
    if plan.measure != "value":
        return _rank_change(res, cites)
    label = METRIC_LABEL[plan.metric]
    col = Column(key=f"{plan.metric}:{plan.year}", label=f"{label.capitalize()} FY{plan.year}")
    rows = []
    for c in res.ranking:
        rows.append(
            TableRow(
                ticker=c.ticker,
                company=company_name(c.ticker),
                cells={col.key: _table_cell(c, cites)},
            )
        )
    ranked = [c for c in res.ranking if c.value is not None]
    if not ranked:
        return "", Table(columns=[col], rows=rows), 0, len(res.ranking), res.ranking
    word = "highest" if plan.order == "desc" else "lowest"
    by_ticker = {r.ticker: r.cells[col.key] for r in rows}
    named = [
        f"{short_name(c.ticker)} ({by_ticker[c.ticker].display}"
        f"{_ref(by_ticker[c.ticker].citation_ids)})"
        for c in ranked[: plan.limit]
    ]
    if plan.limit == 1:
        top = by_ticker[ranked[0].ticker]
        text = (
            f"In FY{plan.year}, {short_name(ranked[0].ticker)} had the {word} {label}, at "
            f"{top.display}{_ref(top.citation_ids)}."
        )
    else:
        text = (
            f"In FY{plan.year}, the {word} {label}: "
            + ", ".join(f"{i}. {n}" for i, n in enumerate(named, 1))
            + "."
        )
    unranked = len(res.ranking) - len(ranked)
    if unranked:
        text += (
            f" Ranked among the {len(ranked)} companies with a validated figure; "
            f"{unranked} could not be included."
        )
    return text, Table(columns=[col], rows=rows), len(ranked), len(res.ranking), res.ranking


def _rank_change(res: Result, cites: _Cites):
    plan: RankPlan = res.plan
    label = METRIC_LABEL[plan.metric]
    columns = [
        Column(key="start", label=f"FY{plan.from_year}"),
        Column(key="end", label=f"FY{plan.year}"),
        Column(key="change", label="Change"),
    ]
    rows = []
    for r in res.changes:
        rows.append(
            TableRow(ticker=r.ticker, company=company_name(r.ticker), cells=_change_cells(r, cites))
        )

    def score(r: ChangeRow):
        return r.delta if plan.measure == "change" else r.pct

    ranked = [r for r in res.changes if score(r) is not None]
    flat = [c for r in res.changes for c in (r.start, r.end)]
    if not ranked:
        return "", Table(columns=columns, rows=rows), 0, len(res.changes), flat
    by_ticker = {row.ticker: row.cells["change"] for row in rows}
    what = "increase" if plan.order == "desc" else "decrease"
    if plan.measure == "pct_change":
        what = f"percentage {what}"
    period = f"from FY{plan.from_year} to FY{plan.year}"
    named = [
        f"{short_name(r.ticker)} ({by_ticker[r.ticker].display}"
        f"{_ref(by_ticker[r.ticker].citation_ids)})"
        for r in ranked[: plan.limit]
    ]
    if plan.limit == 1:
        text = f"The largest {what} in {label} {period} was at {named[0]}."
    else:
        text = (
            f"Largest {what} in {label} {period}: "
            + ", ".join(f"{i}. {n}" for i, n in enumerate(named, 1))
            + "."
        )
    if plan.order == "asc" and score(ranked[0]) > 0:
        text += f" No company's {label} fell; these are the smallest increases."
    if plan.order == "desc" and score(ranked[0]) < 0:
        text += f" No company's {label} rose; these are the smallest decreases."
    unranked = len(res.changes) - len(ranked)
    if unranked:
        text += (
            f" Ranked among the {len(ranked)} companies with validated figures for both "
            f"years; {unranked} could not be included."
        )
    return text, Table(columns=columns, rows=rows), len(ranked), len(res.changes), flat


def _change_cells(row: ChangeRow, cites: _Cites, prefix: str = "") -> dict[str, TableCell]:
    start, end = _table_cell(row.start, cites), _table_cell(row.end, cites)
    if row.delta is None:
        delta = TableCell(display="—", status="computed")
    else:
        disp = money(row.delta) + (f" ({pct(row.pct)})" if row.pct is not None else "")
        delta = TableCell(
            value_pkr=str(row.delta),
            display=disp,
            status="computed",
            citation_ids=start.citation_ids + end.citation_ids,
        )
    return {f"{prefix}start": start, f"{prefix}end": end, f"{prefix}change": delta}


def _change_sentence(row: ChangeRow, cells: dict[str, TableCell], prefix: str = "") -> str:
    s, e = cells[f"{prefix}start"], cells[f"{prefix}end"]
    direction = "rose" if row.delta > 0 else "fell" if row.delta < 0 else "was unchanged"
    tail = f", a change of {pct(row.pct)}" if row.pct is not None and row.delta != 0 else ""
    return (
        f"{short_name(row.ticker)}'s {METRIC_LABEL[row.metric]} {direction} from "
        f"{s.display}{_ref(s.citation_ids)} in FY{row.start.fiscal_year} to "
        f"{e.display}{_ref(e.citation_ids)} in FY{row.end.fiscal_year}{tail}."
    )


def _change(res: Result, cites: _Cites):
    plan: ChangePlan = res.plan
    columns = [
        Column(key="start", label=f"FY{plan.from_year}"),
        Column(key="end", label=f"FY{plan.to_year}"),
        Column(key="change", label="Change"),
    ]
    rows, sentences = [], []
    for row in res.changes:
        cells = _change_cells(row, cites)
        rows.append(TableRow(ticker=row.ticker, company=company_name(row.ticker), cells=cells))
        if row.delta is not None and len(res.changes) <= 3:
            sentences.append(_change_sentence(row, cells))
    answered = sum(r.delta is not None for r in res.changes)
    if len(res.changes) > 3 and answered:
        sentences.append(
            f"{METRIC_LABEL[plan.metric].capitalize()} from FY{plan.from_year} to "
            f"FY{plan.to_year} for {answered} of {len(res.changes)} companies; "
            "see the table."
        )
    flat = [c for r in res.changes for c in (r.start, r.end)]
    return " ".join(sentences), Table(columns=columns, rows=rows), answered, len(res.changes), flat


def _condition_text(c) -> str:
    verb = "increased" if c.direction == "increase" else "decreased"
    return f"{METRIC_LABEL[c.metric]} {verb} (FY{c.from_year} to FY{c.to_year})"


def _filter(res: Result, cites: _Cites):
    plan: FilterPlan = res.plan
    columns = []
    for i, c in enumerate(plan.conditions):
        label = METRIC_LABEL[c.metric].capitalize()
        columns += [
            Column(key=f"{i}:start", label=f"{label} FY{c.from_year}"),
            Column(key=f"{i}:end", label=f"{label} FY{c.to_year}"),
            Column(key=f"{i}:change", label=f"{label} change"),
        ]
    columns.append(Column(key="match", label="Meets all conditions"))
    by_ticker: dict[str, list[ChangeRow]] = {}
    for r in res.changes:
        by_ticker.setdefault(r.ticker, []).append(r)
    rows = []
    for ticker, crs in by_ticker.items():
        cells: dict[str, TableCell] = {}
        for i, r in enumerate(crs):
            cells.update(_change_cells(r, cites, prefix=f"{i}:"))
        verdict = (
            "yes" if ticker in res.matches else "unknown" if ticker in res.undetermined else "no"
        )
        cells["match"] = TableCell(display=verdict, status="computed")
        rows.append(TableRow(ticker=ticker, company=company_name(ticker), cells=cells))
    rows.sort(key=lambda r: ({"yes": 0, "no": 1, "unknown": 2}[r.cells["match"].display], r.ticker))
    conds = " and ".join(_condition_text(c) for c in plan.conditions)
    checked = len(by_ticker) - len(res.undetermined)
    if res.matches:
        names = []
        for t in res.matches:
            row = next(r for r in rows if r.ticker == t)
            ids = sorted(
                {i for k, v in row.cells.items() if k.endswith(":change") for i in v.citation_ids},
                key=lambda x: int(x[1:]),
            )
            names.append(f"{short_name(t)}{_ref(ids)}")
        text = (
            f"{len(res.matches)} of the {checked} companies with complete data had {conds}: "
            + ", ".join(names)
            + "."
        )
    elif checked:
        text = f"None of the {checked} companies with complete data had {conds}."
    else:
        text = ""
    if res.undetermined and checked:
        text += (
            " Could not check "
            + ", ".join(short_name(t) for t in res.undetermined)
            + " because figures are missing or pending review."
        )
    flat = [c for r in res.changes for c in (r.start, r.end)]
    return text, Table(columns=columns, rows=rows), checked, len(by_ticker), flat


REFUSALS = {
    "not_covered_metric": (
        "That isn't in the data: {detail} is not one of the covered figures. I can answer "
        "about revenue, profit after tax, total debt, total assets and cash, from each "
        "company's unconsolidated annual-report statements."
    ),
    "not_covered_company": (
        "{detail} isn't covered. The data includes 10 PSX cement companies: {companies}."
    ),
    "not_covered_year": "{detail} isn't covered: the data includes FY2024 to FY2026 only.",
    "forecast": (
        "I only report figures that companies have published in their annual reports, so I "
        "can't forecast or predict future values."
    ),
    "not_covered_basis": (
        "Only unconsolidated (standalone company) figures are covered, so I can't answer about "
        "consolidated or group figures. Ask without 'consolidated' to get the standalone figure."
    ),
    "advice": (
        "I can't give investment advice. I can show what the companies reported, for example "
        "how their revenue, profit or debt changed between FY2024 and FY2026."
    ),
    "unsupported_condition": (
        "I can't filter on a negated condition such as 'did not increase'. Ask the positive form "
        "instead (for example 'which companies reduced debt?'), or ask for the change and read "
        "the table."
    ),
    "router_unavailable": (
        "I couldn't interpret that question right now. Try rephrasing it with a company, a "
        "metric (revenue, profit after tax, total debt, total assets or cash) and a fiscal year."
    ),
}
FALLBACK_REFUSAL = (
    "I couldn't match that question to the data. Try asking about revenue, profit after "
    "tax, total debt, total assets or cash for the covered companies and FY2024 to FY2026, "
    'for example: "Which companies increased profit but also took on more debt?"'
)


def compose_refusal(reason: str) -> Answer:
    code, _, detail = reason.partition(":")
    template = REFUSALS.get(code)
    if template:
        companies = ", ".join(
            short_name(t) for t in sorted(load_companies(get_settings().companies_path))
        )
        text = template.format(detail=detail, companies=companies)
    else:
        text = FALLBACK_REFUSAL
    return Answer(route="unanswerable", status="refused", text=text, reason=reason)
