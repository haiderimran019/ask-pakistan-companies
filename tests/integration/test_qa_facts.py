import json

import pytest

from apc.qa.facts import fetch_facts

pytestmark = pytest.mark.integration

MART = """
CREATE TABLE analytics.mart_qa_facts (
    ticker text, company text, fiscal_year int, period_end date, metric_code text,
    metric_name text, basis text, value_pkr numeric, currency text, is_answerable bool,
    restated_flag bool, restatement_pending bool DEFAULT false, restated_value_pkr numeric,
    restated_citations jsonb,
    citations jsonb, source_url text, sha256 text, document_id uuid,
    extraction_methods text, confidence numeric)"""


def test_template_runs_as_reader_and_never_returns_other_bases(conn):
    conn.execute("DROP TABLE IF EXISTS analytics.mart_qa_facts")
    conn.execute(MART)
    cite = json.dumps([{"page_no": 3, "bbox": [1, 2, 3, 4], "raw_text": "1,000"}])
    insert = (
        "INSERT INTO analytics.mart_qa_facts (ticker, company, fiscal_year, metric_code, "
        "metric_name, basis, value_pkr, currency, is_answerable, restated_flag, citations) "
        "VALUES (%s, 'X', 2026, 'revenue', 'Revenue', %s, %s, 'PKR', true, false, %s)"
    )
    conn.execute(insert, ("LUCK", "unconsolidated", 1000, cite))
    conn.execute(insert, ("LUCK", "consolidated", 9999, cite))
    conn.execute("SET ROLE apc_reader")
    try:
        facts = fetch_facts(conn, ["LUCK"], ["revenue"], [2026])
    finally:
        conn.execute("RESET ROLE")
    assert len(facts) == 1
    assert facts[0].value_pkr == 1000 and facts[0].citations[0]["page_no"] == 3
