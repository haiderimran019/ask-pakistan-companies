from decimal import Decimal

import pytest

from apc.llm.client import CallRecord, PostgresLedger

pytestmark = pytest.mark.integration


def test_ledger_survives_caller_rollback_and_sums_today(conn, migrated):
    ledger = PostgresLedger(migrated.psycopg_conninfo)
    try:
        conn.execute("SELECT 1")  # caller has an open transaction...
        ledger.record(CallRecord("test", "p", "m", 10, 5, Decimal("0.012"), 30, "ok"))
        ledger.record(CallRecord("test", "p", "m", 0, 0, Decimal(0), 0, "refused_cap", "cap"))
        conn.rollback()  # ...that is rolled back; the ledger rows must stay.
        assert ledger.spent_today() == Decimal("0.012")
        n = conn.execute("SELECT count(*) AS n FROM ops.llm_call").fetchone()["n"]
        assert n == 2
    finally:
        ledger.close()
