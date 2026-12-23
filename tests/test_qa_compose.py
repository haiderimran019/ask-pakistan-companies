import re
from decimal import Decimal

from apc.qa.compose import compose_numeric, compose_refusal, money
from apc.qa.compute import run
from apc.qa.facts import Fact
from apc.qa.plan import ChangePlan, Condition, FactsPlan, FilterPlan, RankPlan

# Synthetic values: they test formatting and citation plumbing, not real company figures.


def fact(ticker, metric, year, value, ok=True, restated=None, page=10):
    cite = {
        "candidate_id": f"{ticker}{metric}{year}",
        "document_id": f"doc-{ticker}-{year}",
        "page_no": page,
        "bbox": [1.0, 2.0, 3.0, 4.0],
        "raw_text": "1,234",
        "raw_label": "Label",
        "component": metric,
    }
    rcite = {**cite, "candidate_id": f"r{ticker}{metric}{year}", "page_no": page + 50}
    return Fact(
        ticker=ticker,
        company=ticker,
        fiscal_year=year,
        metric=metric,
        metric_name=metric,
        value_pkr=Decimal(value),
        currency="PKR",
        is_answerable=ok,
        restated_flag=restated is not None,
        restated_value_pkr=Decimal(restated) if restated is not None else None,
        citations=(cite,),
        restated_citations=(rcite,) if restated is not None else (),
        source_url="https://example.test/ar.pdf",
    )


def numbers_in(text: str) -> set[str]:
    return set(re.findall(r"PKR [\d,.]+ ?(?:bn|mn)?", text))


def test_money_formatting():
    assert money(Decimal("12345678901")) == "PKR 12.35 bn"
    assert money(Decimal("-412600000")) == "-PKR 412.6 mn"
    assert money(Decimal("18250")) == "PKR 18,250"


def test_every_number_in_text_is_followed_by_a_citation():
    res = run(
        FactsPlan(companies=["LUCK", "KOHC"], metrics=["revenue"], years=[2026]),
        [fact("LUCK", "revenue", 2026, "5e9"), fact("KOHC", "revenue", 2026, "2e9")],
    )
    a = compose_numeric(res)
    assert a.status == "answered"
    for m in re.finditer(r"PKR [\d,.]+ (?:bn|mn)", a.text):
        assert re.match(r" \[c\d+\]", a.text[m.end() :]), a.text
    ids = {c.id for c in a.citations}
    assert set(re.findall(r"\[(c\d+)\]", a.text)) <= ids
    assert all(c.page_no and c.bbox and c.document_id for c in a.citations)


def test_missing_and_unvalidated_are_disclosed_and_status_partial():
    res = run(
        FactsPlan(companies=["LUCK"], metrics=["cash"], years=[2024, 2025, 2026]),
        [fact("LUCK", "cash", 2026, "1e9"), fact("LUCK", "cash", 2025, "9e9", ok=False)],
    )
    a = compose_numeric(res)
    assert a.status == "partial"
    assert any("pending review" in n and "FY2025" in n for n in a.notes)
    assert any("No figure was extracted" in n and "FY2024" in n for n in a.notes)
    cells = a.table.rows[0].cells
    assert cells["cash:2025"].value_pkr is None and cells["cash:2025"].status == "not_validated"
    assert "9.00" not in a.model_dump_json()  # an unvalidated value never leaks out


def test_nothing_available_is_refused():
    a = compose_numeric(run(RankPlan(metric="cash", year=2024), []))
    assert a.status == "refused" and a.text.startswith("No validated figures")


def test_restatement_is_disclosed_with_its_own_citation():
    res = run(
        FactsPlan(companies=["LUCK"], metrics=["revenue"], years=[2025]),
        [fact("LUCK", "revenue", 2025, "5e9", restated="5.5e9")],
    )
    a = compose_numeric(res)
    note = next(n for n in a.notes if "FY2026 report" in n)
    assert "PKR 5.50 bn" in note
    restated = [c for c in a.citations if c.kind == "restated"]
    assert restated and restated[0].page_no == 60 and f"[{restated[0].id}]" in note


def test_rank_text_names_leader_and_counts_unranked():
    facts = [fact("LUCK", "total_assets", 2026, "9e9"), fact("KOHC", "total_assets", 2026, "3e9")]
    a = compose_numeric(run(RankPlan(metric="total_assets"), facts))
    assert a.text.startswith("In FY2026, Lucky Cement had the highest total assets, at PKR 9.00 bn")
    assert "8 could not be included" in a.text and a.status == "partial"


def test_change_text_and_percent():
    res = run(
        ChangePlan(metric="revenue", companies=["MLCF"], from_year=2024),
        [fact("MLCF", "revenue", 2024, "4e9"), fact("MLCF", "revenue", 2026, "5e9")],
    )
    a = compose_numeric(res)
    assert "rose from PKR 4.00 bn [c1] in FY2024 to PKR 5.00 bn [c2] in FY2026" in a.text
    assert "+25.0%" in a.text
    assert a.table.rows[0].cells["change"].citation_ids == ["c1", "c2"]


def test_filter_answer_lists_matches_and_undetermined():
    plan = FilterPlan(
        conditions=[
            Condition(metric="profit_after_tax", direction="increase"),
            Condition(metric="total_debt", direction="increase"),
        ],
        companies=["LUCK", "KOHC", "DGKC"],
    )
    facts = [
        fact("LUCK", "profit_after_tax", 2025, "1e9"),
        fact("LUCK", "profit_after_tax", 2026, "2e9"),
        fact("LUCK", "total_debt", 2025, "5e9"),
        fact("LUCK", "total_debt", 2026, "6e9"),
        fact("KOHC", "profit_after_tax", 2025, "1e9"),
        fact("KOHC", "profit_after_tax", 2026, "2e9"),
        fact("KOHC", "total_debt", 2025, "6e9"),
        fact("KOHC", "total_debt", 2026, "5e9"),
    ]
    a = compose_numeric(run(plan, facts), notes=["No years given."])
    assert a.text.startswith(
        "1 of the 2 companies with complete data had profit after tax "
        "increased (FY2025 to FY2026) and total debt increased"
    )
    assert "Lucky Cement [c" in a.text and "Could not check D.G. Khan Cement" in a.text
    assert [r.ticker for r in a.table.rows] == ["LUCK", "KOHC", "DGKC"]
    assert a.notes[0] == "No years given."


def test_refusals_explain_scope():
    assert "EBITDA is not one of the covered" in compose_refusal("not_covered_metric:EBITDA").text
    assert "Kohat Cement" in compose_refusal("not_covered_company:Gharibwal Cement").text
    assert compose_refusal("not_understood").status == "refused"


def test_display_rounds_half_up():
    assert money(Decimal("1250000000")) == "PKR 1.25 bn"
    assert money(Decimal("1235000000")) == "PKR 1.24 bn"  # half-even would give 1.24 too
    assert money(Decimal("1245000000")) == "PKR 1.25 bn"  # half-even would give 1.24
    assert money(Decimal("2450000")) == "PKR 2.5 mn"


def test_rank_by_change_answer_names_the_leader_with_citations():
    facts = [
        fact("KOHC", "total_debt", 2025, "100000000"),
        fact("KOHC", "total_debt", 2026, "300000000"),
        fact("LUCK", "total_debt", 2025, "500000000"),
        fact("LUCK", "total_debt", 2026, "550000000"),
    ]
    plan = RankPlan(
        metric="total_debt", year=2026, from_year=2025, measure="change", companies=["KOHC", "LUCK"]
    )
    a = compose_numeric(run(plan, facts))
    assert a.status == "answered"
    assert "largest increase" in a.text and "Kohat" in a.text
    assert re.search(r"\[c\d+\]", a.text)


def test_new_refusal_codes_have_wording():
    for code in ("not_covered_basis", "advice", "unsupported_condition", "router_unavailable:X"):
        text = compose_refusal(code).text
        assert text and "couldn't match" not in text


def test_pending_restatement_is_noted_without_a_value():
    from dataclasses import replace

    f = replace(fact("KOHC", "revenue", 2025, "1000000000"), restatement_pending=True)
    a = compose_numeric(run(FactsPlan(companies=["KOHC"], metrics=["revenue"], years=[2025]), [f]))
    pending = [n for n in a.notes if "pending review" in n]
    assert len(pending) == 1 and "PKR" not in pending[0]
    assert all(c.kind != "restated" for c in a.citations)
