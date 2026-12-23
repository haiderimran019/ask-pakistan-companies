"""The real service against a throwaway database: reader/writer roles, the fact template,
composition and the query log. The marts are created by hand with synthetic values (dbt
builds them in production); these are not real company figures."""

import json

import pytest

from apc.api.service import QAService, SharedLedger
from apc.db import set_role_passwords

pytestmark = pytest.mark.integration

TICKERS = ["ACPL", "BWCL", "CHCC", "DGKC", "FCCL", "KOHC", "LUCK", "MLCF", "PIOC", "POWER"]


@pytest.fixture
def service(conn, migrated):
    set_role_passwords(
        conn,
        {
            migrated.api_reader_user: migrated.api_reader_password.get_secret_value(),
            migrated.api_writer_user: migrated.api_writer_password.get_secret_value(),
        },
    )
    for t in ("mart_qa_facts", "dim_document", "dim_company"):
        conn.execute(f"DROP TABLE IF EXISTS analytics.{t}")
    conn.execute(
        "CREATE TABLE analytics.dim_company (company_id int, ticker text, legal_name text)"
    )
    conn.execute("""CREATE TABLE analytics.dim_document (document_id uuid, company_id int,
        ticker text, fiscal_year int, object_key text, source_url text, sha256 text,
        page_count int)""")
    conn.execute("""CREATE TABLE analytics.mart_qa_facts (ticker text, company text,
        fiscal_year int, period_end date, metric_code text, metric_name text, basis text,
        value_pkr numeric, currency text, is_answerable bool, restated_flag bool,
        restatement_pending bool DEFAULT false,
        restated_value_pkr numeric, restated_citations jsonb, citations jsonb,
        source_url text, sha256 text, document_id uuid, extraction_methods text,
        confidence numeric)""")
    for i, t in enumerate(TICKERS, 1):
        conn.execute("INSERT INTO analytics.dim_company VALUES (%s, %s, %s)", (i, t, t))

    def fact(t, metric, year, value, ok=True):
        cite = json.dumps(
            [
                {
                    "document_id": "00000000-0000-0000-0000-000000000001",
                    "page_no": 70,
                    "bbox": [1, 2, 3, 4],
                    "raw_text": str(value),
                }
            ]
        )
        conn.execute(
            "INSERT INTO analytics.mart_qa_facts (ticker, company, fiscal_year, metric_code, "
            "metric_name, basis, value_pkr, currency, is_answerable, restated_flag, citations) "
            "VALUES (%s, %s, %s, %s, %s, 'unconsolidated', %s, 'PKR', %s, false, %s)",
            (t, t, year, metric, metric, value, ok, cite),
        )

    # KOHC: profit up, debt up -> match. DGKC: profit up, debt down -> no. PIOC: debt pending.
    for t, p25, p26, d25, d26 in [("KOHC", 1e9, 2e9, 5e9, 6e9), ("DGKC", 1e9, 2e9, 6e9, 5e9)]:
        fact(t, "profit_after_tax", 2025, p25)
        fact(t, "profit_after_tax", 2026, p26)
        fact(t, "total_debt", 2025, d25)
        fact(t, "total_debt", 2026, d26)
    fact("PIOC", "profit_after_tax", 2025, 1e9)
    fact("PIOC", "profit_after_tax", 2026, 2e9)
    fact("PIOC", "total_debt", 2025, 1e9)
    fact("PIOC", "total_debt", 2026, 2e9, ok=False)
    conn.commit()
    svc = QAService(migrated, ledger=SharedLedger(migrated.writer_conninfo))
    yield svc
    for t in ("mart_qa_facts", "dim_document", "dim_company"):
        conn.execute(f"DROP TABLE IF EXISTS analytics.{t}")
    conn.execute("TRUNCATE ops.query_log")
    conn.commit()


def test_example_question_end_to_end(service, conn):
    a = service.ask("Which companies increased profit but also took on more debt?", "abc")
    assert a.route == "numeric" and a.status == "partial"
    assert a.text.startswith("1 of the 2 companies with complete data")
    assert "Kohat Cement [c" in a.text  # the match, with citations to its figures
    assert "Could not check" in a.text and "Pioneer" in a.text
    assert a.citations and all(c.page_no == 70 for c in a.citations)
    log = conn.execute("SELECT route, status, client_hash, plan FROM ops.query_log").fetchone()
    assert (log["route"], log["status"], log["client_hash"]) == ("numeric", "partial", "abc")
    assert log["plan"]["kind"] == "change_filter"


def test_refusal_is_logged_and_health_reads_as_reader(service, conn):
    a = service.ask("What is Lucky's EBITDA?", None)
    assert a.status == "refused" and a.route == "unanswerable"
    h = service.health()
    assert h["queries_7d"]["count"] == 1 and h["queries_7d"]["refused"] == 1
    assert h["facts"]["total"] == 12 and h["facts"]["answerable"] == 11
    assert service.companies()[0]["ticker"] == "ACPL"


def test_narrative_without_llm_is_refused_politely(service):
    a = service.ask("Why did Kohat's profit rise?", None)
    assert a.route == "narrative" and a.reason == "llm_disabled"
