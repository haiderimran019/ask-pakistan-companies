import psycopg
import pytest
from alembic import command

from apc.config import Settings
from tests.integration.conftest import alembic_config

pytestmark = pytest.mark.integration


def test_migrations_round_trip(pg_settings: Settings):
    cfg = alembic_config(pg_settings)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    with psycopg.connect(pg_settings.psycopg_conninfo) as c:
        tables = {
            r[0]
            for r in c.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'ops'"
            )
        }
    assert {"company", "source_document", "pipeline_run", "quarantine"} <= tables


def test_only_one_current_document_per_company_year(conn):
    conn.execute(
        "INSERT INTO ops.company (ticker, legal_name, fy_end_month, website, psx_url) "
        "VALUES ('PIOC', 'Pioneer Cement Limited', 6, 'pioneercement.com', 'x')"
    )
    insert = (
        "INSERT INTO ops.source_document (company_id, fiscal_year, period_end, doc_type, "
        "source_url, acquired_via, sha256, byte_size, object_key, downloaded_at) "
        "VALUES (1, 2026, '2026-06-30', 'annual_report', 'https://x', 'download', "
        "%s, 10, %s, now())"
    )
    conn.execute(insert, ("a" * 64, "k1"))
    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(insert, ("b" * 64, "k2"))


def test_new_run_closes_abandoned_run_for_same_subject(conn):
    from apc import db

    first = db.start_run(conn, "ingest", subject="PIOC/2026/annual_report")
    second = db.start_run(conn, "ingest", subject="PIOC/2026/annual_report")
    other = db.start_run(conn, "ingest", subject="LUCK/2026/annual_report")
    rows = {
        str(r["run_id"]): r
        for r in conn.execute("SELECT run_id, status, error FROM ops.pipeline_run").fetchall()
    }
    assert rows[first]["status"] == "failed" and "abandoned" in rows[first]["error"]
    assert rows[second]["status"] == "running"
    assert rows[other]["status"] == "running"
