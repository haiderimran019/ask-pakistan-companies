"""Rule-based extraction of the five metrics and the debt components (ADR-0004).

Every rule is a label pattern on a known statement, optionally limited to a section. Rules
are ordered: the first rule that matches wins for headline metrics, so "Net sales" beats
"Sales" when a statement shows gross and net lines. Debt components may match several rows
(e.g. "Long-term financing" and "Loan from sponsor"); each row becomes its own candidate and
the component is their sum.

A rule never produces a number by itself: the value is always the printed cell of a parsed
row, kept with its page and bounding box.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from apc.extract.rows import BBox, PageRows, Row, parse_statement_rows
from apc.extract.statements import StatementSection, StatementType
from apc.parse.pdf import ParsedPage

EXTRACTOR_VERSION = "rules-v2"

HEADLINE = ("revenue", "profit_after_tax", "total_assets", "cash")
DEBT_COMPONENTS = (
    "debt.long_term_financing",
    "debt.current_portion_ltf",
    "debt.short_term_borrowings",
    "debt.lease_liabilities",
)
LIABILITY_SECTIONS = {"non_current_liabilities", "current_liabilities"}


@dataclass(frozen=True)
class Rule:
    rule_id: str
    metric: str
    statement: StatementType
    pattern: str
    sections: frozenset[str] | None = None  # None: any section
    exclude: str | None = None

    def matches(self, row: Row) -> bool:
        label = normalise_label(row.label)
        if not re.search(self.pattern, label):
            return False
        if self.exclude and re.search(self.exclude, label):
            return False
        return self.sections is None or row.section is None or row.section in self.sections


def normalise_label(label: str) -> str:
    t = label.lower().replace("\u2013", "-").replace("\u2014", "-").replace("\u2019", "'")
    t = re.sub(r"\(note[^)]*\)", "", t)
    t = re.sub(r"[^a-z0-9/()'&\- ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip(" -")


BS, PL = StatementType.BALANCE_SHEET, StatementType.PROFIT_OR_LOSS
_NC = frozenset({"non_current_liabilities"})
_CL = frozenset({"current_liabilities"})
_CA = frozenset({"current_assets"})

RULES: tuple[Rule, ...] = (
    # Revenue: net of sales tax, excise and discounts.
    Rule("revenue.net_first", "revenue", PL, r"^net (sales|revenue|turnover)\b"),
    Rule(
        "revenue.net_suffix",
        "revenue",
        PL,
        r"^(sales|revenue|turnover)( from contracts? with customers)?( ?- ?| )?net\b",
    ),
    Rule(
        "revenue.contracts",
        "revenue",
        PL,
        r"^revenue from contracts? with customers\b",
        exclude=r"gross",
    ),
    Rule("revenue.plain", "revenue", PL, r"^(sales|revenue|turnover)$"),
    # Profit after tax.
    Rule(
        "pat.for_the_year",
        "profit_after_tax",
        PL,
        r"^(net )?(\(loss\)/ ?profit|profit ?/ ?\(loss\)|profit|loss|\(loss\) / profit)"
        r" for the (year|period)\b",
        exclude=r"comprehensive|attributable|before",
    ),
    Rule(
        "pat.after_tax",
        "profit_after_tax",
        PL,
        r"^(net )?(profit|\(loss\)/ ?profit|profit ?/ ?\(loss\)) after (tax|taxation)\b",
        exclude=r"comprehensive|attributable",
    ),
    # Total assets as stated.
    Rule("total_assets.stated", "total_assets", BS, r"^total assets$"),
    # Cash and bank balances (short-term investments excluded).
    Rule(
        "cash.bank_balances",
        "cash",
        BS,
        r"^cash (and|&) (bank|cash at bank)( balances?)?$|^cash (in hand )?(and|&) (at )?banks?"
        r"( balances)?$",
        sections=_CA,
    ),
    Rule("cash.equivalents", "cash", BS, r"^cash (and|&) cash equivalents$", sections=_CA),
    Rule("cash.bank_only", "cash", BS, r"^(bank balances|balances with banks)$", sections=_CA),
    # Debt components (ADR-0004).
    Rule(
        "debt.ltf",
        "debt.long_term_financing",
        BS,
        r"^(long[- ]term|non[- ]current) (financ\w*|loans?|borrowings?|debts?)\b"
        r"|^(term finance certificates|sukuks?|redeemable capital|syndicated (term )?finance)"
        r"|^loans? from (related part\w*|sponsors?|directors?|associated? \w+|holding \w+)",
        sections=_NC,
        exclude=r"current portion|current maturit|lease|deferred|accrued|interest|mark-?up",
    ),
    Rule(
        "debt.current_portion",
        "debt.current_portion_ltf",
        BS,
        r"^current (portion|maturity|maturities) of (long[- ]term|non[- ]current)\b",
        sections=_CL,
        exclude=r"lease|deferred",
    ),
    Rule(
        "debt.short_term",
        "debt.short_term_borrowings",
        BS,
        r"^short[- ]term (borrowings?|financ\w*|loans?|running finance)"
        r"|^running finance|^finances? under mark-?up arrangements|^export re-?finance"
        r"|^(bank )?borrowings? from (banks|financial institutions)|^bank borrowings?$",
        sections=_CL,
        exclude=r"accrued|interest|mark-?up (accrued|payable)",
    ),
    Rule(
        "debt.lease",
        "debt.lease_liabilities",
        BS,
        r"lease liabilit(y|ies)|liabilit(y|ies) against assets subject to finance lease",
        sections=frozenset(LIABILITY_SECTIONS),
        exclude=r"deferred|right[- ]of[- ]use",
    ),
)


@dataclass
class Candidate:
    metric_code: str
    column_role: str  # current | prior
    fiscal_year: int
    period_end: date
    statement_type: StatementType
    raw_label: str
    raw_text: str
    value_as_printed: Decimal
    unit_scale: int
    page_no: int
    bbox: BBox | None
    method: str
    confidence: float
    restated: bool = False
    section: str | None = None
    notes: list[str] = field(default_factory=list)
    line_no: int = 0

    @property
    def normalized_value(self) -> Decimal:
        return self.value_as_printed * self.unit_scale


@dataclass
class StatementRows:
    statement_type: StatementType
    unit_scale: int
    pages: list[PageRows]

    def rows(self) -> list[Row]:
        return [r for p in self.pages for r in p.rows]

    def restated(self, page_no: int, panel: int) -> bool:
        for p in self.pages:
            if p.page_no == page_no and panel < len(p.panels):
                return p.panels[panel].prior.restated
        return False


def statement_rows(
    pages: list[ParsedPage], primary: dict[StatementType, StatementSection], fiscal_year: int
) -> dict[StatementType, StatementRows]:
    """Rows of each primary statement. A statement with no unit header is skipped: it is
    quarantined as unit_scale_unknown, and no fact is taken without a unit."""
    by_no = {p.page_no: p for p in pages}
    out = {}
    for stype, section in primary.items():
        if section.unit_scale is None:
            continue
        sp = [by_no[n] for n in section.pages if n in by_no]
        if section.x_range is not None:  # one of two statements printed side by side
            x0, x1 = section.x_range
            sp = [replace(p, words=[w for w in p.words if x0 <= w.x0 < x1]) for p in sp]
        out[stype] = StatementRows(stype, section.unit_scale, parse_statement_rows(sp, fiscal_year))
    return out


def period_end(year: int, fy_end_month: int) -> date:
    return date(year, fy_end_month, calendar.monthrange(year, fy_end_month)[1])


def _candidates_for_row(
    row: Row, rule: Rule, st: StatementRows, fy: int, fy_end_month: int, confidence: float
) -> list[Candidate]:
    out = []
    for role, year in (("current", fy), ("prior", fy - 1)):
        cell = row.cells.get(role)
        if cell is None:
            continue
        notes = []
        if rule.sections and row.section is None:
            notes.append("section not detected; matched on label only")
        if rule.rule_id == "debt.current_portion" and "non-current liabilities" in normalise_label(
            row.label
        ).replace("non current", "non-current"):
            notes.append("combined current portion of non-current liabilities")
        out.append(
            Candidate(
                metric_code=rule.metric,
                column_role=role,
                fiscal_year=year,
                period_end=period_end(year, fy_end_month),
                statement_type=st.statement_type,
                raw_label=row.label,
                raw_text=cell.raw,
                value_as_printed=cell.value,
                unit_scale=st.unit_scale,
                page_no=row.page_no,
                bbox=cell.bbox,
                method=f"rule:{rule.rule_id}",
                confidence=confidence - (0.15 if notes else 0),
                restated=role == "prior" and st.restated(row.page_no, row.panel),
                section=row.section,
                notes=notes,
                line_no=row.line_no,
            )
        )
    return out


@dataclass
class RuleResult:
    candidates: list[Candidate]
    missing: list[str]  # headline metrics with no rule match: LLM fallback goes here


ASSET_SECTIONS = frozenset({"assets", "non_current_assets", "current_assets"})
EQUITY_LIABILITY_SECTIONS = frozenset(
    {
        "equity_and_liabilities",
        "equity",
        "non_current_liabilities",
        "current_liabilities",
        "contingencies",
    }
)
GRAND_TOTAL_RULE = Rule("total_assets.grand_total", "total_assets", BS, r"^$")
# Helper fact for the balance-sheet identity check (assets = equity + liabilities). It is
# validation evidence, not one of the five metrics, and is never shown as an answer.
EQ_LIAB = "check.total_equity_and_liabilities"
EQ_LIAB_RULE = Rule(
    "check.eq_liab.stated", EQ_LIAB, BS, r"^total (equity and liabilities|liabilities and equity)$"
)
EQ_LIAB_GRAND_RULE = Rule("check.eq_liab.grand_total", EQ_LIAB, BS, r"^$")


def grand_total(rows: list[Row], sections: frozenset[str]) -> Row | None:
    """The unlabelled grand total of one side of a balance sheet, verified by arithmetic.

    Many reports print the side totals without a label. A row qualifies only if it has no
    label and, in both year columns, equals exactly the sum of a run of at least two
    unlabelled subtotals immediately above it on the same side. A run, not all of them: a
    group subtotal (e.g. long-term investments) nests inside the non-current subtotal.
    """
    subtotals = [r for r in rows if r.section in sections and not r.label and r.cells]
    for i, cand in enumerate(subtotals):
        if set(cand.cells) != {"current", "prior"}:
            continue
        for k in range(i - 2, -1, -1):
            prev = subtotals[k:i]
            if all(
                all(role in p.cells for p in prev)
                and sum(p.cells[role].value for p in prev) == cand.cells[role].value
                for role in ("current", "prior")
            ):
                return cand
    return None


def apply_rules(
    statements: dict[StatementType, StatementRows], fiscal_year: int, fy_end_month: int
) -> RuleResult:
    candidates: list[Candidate] = []
    missing: list[str] = []
    for metric in HEADLINE:
        rules = [r for r in RULES if r.metric == metric]
        st = statements.get(rules[0].statement)
        found = False
        if st is not None:
            for rank, rule in enumerate(rules):
                rows = [r for r in st.rows() if rule.matches(r)]
                if rows:
                    conf = 0.95 - 0.05 * rank - (0.1 if len(rows) > 1 else 0)
                    cands = _candidates_for_row(rows[0], rule, st, fiscal_year, fy_end_month, conf)
                    if len(rows) > 1:
                        for c in cands:
                            c.notes.append(f"{len(rows)} rows matched; first one used")
                    candidates.extend(cands)
                    found = bool(cands)
                    break
        if not found and metric == "total_assets" and st is not None:
            row = grand_total(st.rows(), ASSET_SECTIONS)
            if row is not None:
                cands = _candidates_for_row(
                    row, GRAND_TOTAL_RULE, st, fiscal_year, fy_end_month, 0.9
                )
                for c in cands:  # verified by arithmetic, so not flagged for review
                    c.raw_label = "(unlabelled total of assets = sum of asset subtotals)"
                candidates.extend(cands)
                found = bool(cands)
        if not found:
            missing.append(metric)
    bs = statements.get(BS)
    if bs is not None:
        rows = [r for r in bs.rows() if EQ_LIAB_RULE.matches(r)]
        if rows:
            candidates.extend(
                _candidates_for_row(rows[0], EQ_LIAB_RULE, bs, fiscal_year, fy_end_month, 0.95)
            )
        elif (row := grand_total(bs.rows(), EQUITY_LIABILITY_SECTIONS)) is not None:
            cands = _candidates_for_row(row, EQ_LIAB_GRAND_RULE, bs, fiscal_year, fy_end_month, 0.9)
            for c in cands:
                c.raw_label = "(unlabelled total of equity and liabilities)"
            candidates.extend(cands)
    for metric in DEBT_COMPONENTS:
        rule_list = [r for r in RULES if r.metric == metric]
        rows = (
            [] if bs is None else [(r, ru) for r in bs.rows() for ru in rule_list if ru.matches(r)]
        )
        if rows:
            for row, rule in rows:
                candidates.extend(
                    _candidates_for_row(row, rule, bs, fiscal_year, fy_end_month, 0.9)
                )
        elif bs is not None and any(r.section in LIABILITY_SECTIONS for r in bs.rows()):
            # The liabilities were parsed and no such line exists: the component is zero,
            # cited to the statement page and flagged for review (ADR-0004).
            first = next(r for r in bs.rows() if r.section in LIABILITY_SECTIONS)
            for role, year in (("current", fiscal_year), ("prior", fiscal_year - 1)):
                candidates.append(
                    Candidate(
                        metric_code=metric,
                        column_role=role,
                        fiscal_year=year,
                        period_end=period_end(year, fy_end_month),
                        statement_type=BS,
                        raw_label="",
                        raw_text="",
                        value_as_printed=Decimal(0),
                        unit_scale=bs.unit_scale,
                        page_no=first.page_no,
                        bbox=None,
                        method="absent_line",
                        confidence=0.6,
                        notes=["no such line in the statement of financial position"],
                    )
                )
        else:
            missing.append(metric)
    return RuleResult(candidates, missing)
