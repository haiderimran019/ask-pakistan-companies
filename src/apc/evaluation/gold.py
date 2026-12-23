"""Gold labels (filled in by hand) and the evaluation question set."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from apc.config import REPO_ROOT
from apc.qa.facts import Fact

GOLD_PATH = REPO_ROOT / "eval" / "gold" / "facts_gold.csv"
QUESTIONS_PATH = REPO_ROOT / "eval" / "questions.jsonl"
SPLIT_PATH = REPO_ROOT / "eval" / "split.json"
RESULTS_DIR = REPO_ROOT / "eval" / "results"


@dataclass(frozen=True)
class GoldFact:
    ticker: str
    fiscal_year: int
    metric: str
    split: str
    value_pkr: Decimal | None
    pdf_page: int | None
    notes: str

    @property
    def labelled(self) -> bool:
        return self.value_pkr is not None


def _decimal(s: str) -> Decimal | None:
    s = (s or "").strip().replace(",", "")
    if not s:
        return None
    try:
        return Decimal(s)
    except InvalidOperation as e:
        raise ValueError(f"not a number in gold value_pkr: {s!r}") from e


def load_gold(path: Path = GOLD_PATH) -> list[GoldFact]:
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    out = []
    for r in rows:
        page = (r.get("pdf_page") or "").strip()
        out.append(
            GoldFact(
                ticker=r["ticker"],
                fiscal_year=int(r["fiscal_year"]),
                metric=r["metric"],
                split=r["split"],
                value_pkr=_decimal(r.get("value_pkr", "")),
                pdf_page=int(page) if page else None,
                notes=r.get("labeler_notes", ""),
            )
        )
    return out


def gold_as_facts(gold: list[GoldFact]) -> list[Fact]:
    """Labelled gold rows in the shape the QA code computes over, so the expected answer to
    a question is produced by the same deterministic code as the real one."""
    return [
        Fact(
            ticker=g.ticker,
            company=g.ticker,
            fiscal_year=g.fiscal_year,
            metric=g.metric,
            metric_name=g.metric,
            value_pkr=g.value_pkr,
            currency="PKR",
            is_answerable=True,
            restated_flag=False,
            restated_value_pkr=None,
            citations=(
                {
                    "page_no": g.pdf_page,
                    "document_id": None,
                    "bbox": None,
                    "raw_text": None,
                    "component": g.metric,
                },
            ),
            restated_citations=(),
            source_url=None,
        )
        for g in gold
        if g.labelled
    ]


@dataclass(frozen=True)
class EvalQuestion:
    id: str
    question: str
    category: str
    split: str
    expected_route: str
    expected_plan: dict[str, Any] | None
    expected_reason: str | None


def load_questions(path: Path = QUESTIONS_PATH) -> list[EvalQuestion]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            out.append(
                EvalQuestion(
                    id=d["id"],
                    question=d["question"],
                    category=d["category"],
                    split=d["split"],
                    expected_route=d["expected_route"],
                    expected_plan=d.get("expected_plan"),
                    expected_reason=d.get("expected_reason"),
                )
            )
    return out


def load_split(path: Path = SPLIT_PATH) -> dict[str, list[str]]:
    return json.loads(path.read_text())
