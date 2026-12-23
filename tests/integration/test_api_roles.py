import psycopg
import pytest

pytestmark = pytest.mark.integration


def _try(conn, role: str, query: str) -> bool:
    """Run `query` as `role` inside a savepoint; True if Postgres allowed it."""
    try:
        with conn.transaction():
            conn.execute(f"SET LOCAL ROLE {role}")
            conn.execute(query)
    except psycopg.errors.InsufficientPrivilege:
        return False
    return True


def test_reader_sees_only_marts_and_health_columns(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS analytics.probe (i int)")  # as dbt would
    assert _try(conn, "apc_reader", "SELECT * FROM analytics.probe")
    assert _try(conn, "apc_reader", "SELECT stage, reason_code FROM ops.quarantine")
    assert not _try(conn, "apc_reader", "SELECT detail FROM ops.quarantine")
    assert not _try(conn, "apc_reader", "SELECT * FROM ops.fact_candidate")
    assert not _try(conn, "apc_reader", "SELECT question FROM ops.query_log")
    assert not _try(conn, "apc_reader", "INSERT INTO analytics.probe VALUES (1)")


def test_api_writer_can_only_append_logs(conn):
    assert _try(
        conn,
        "apc_api",
        "INSERT INTO ops.query_log (question, route, status, latency_ms) "
        "VALUES ('q', 'numeric', 'answered', 5)",
    )
    assert _try(
        conn,
        "apc_api",
        "INSERT INTO ops.llm_call (purpose, provider, model, status) VALUES ('t', 'p', 'm', 'ok')",
    )
    assert not _try(conn, "apc_api", "SELECT * FROM ops.query_log")
    assert not _try(conn, "apc_api", "DELETE FROM ops.llm_call")
    assert not _try(conn, "apc_api", "SELECT * FROM ops.fact_candidate")


def test_reader_role_sessions_are_read_only(conn):
    # Role-level settings apply at login, so check them in the catalog.
    rows = conn.execute(
        """SELECT unnest(s.setconfig) AS setting FROM pg_db_role_setting s
             JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname = 'apc_reader'"""
    ).fetchall()
    settings = {r["setting"] for r in rows}
    assert "default_transaction_read_only=on" in settings
    assert "statement_timeout=3s" in settings
