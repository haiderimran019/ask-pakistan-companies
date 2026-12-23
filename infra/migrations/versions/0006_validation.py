"""ops.validation_result and the equity-and-liabilities helper metric

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    cols = ("metric_code", "name", "parent_code", "statement_type", "definition", "sign_rule")
    table = sa.table("metric", *(sa.column(c) for c in cols), schema="ops")
    op.bulk_insert(
        table,
        [
            {
                "metric_code": "check.total_equity_and_liabilities",
                "name": "Total equity and liabilities (validation only)",
                "parent_code": None,
                "statement_type": "balance_sheet",
                "definition": "Total of equity and liabilities as stated, or the unlabelled total "
                "that equals the sum of the equity and liability subtotals. Used only to check "
                "that assets = equity + liabilities; never shown as an answer.",
                "sign_rule": "positive",
            }
        ],
    )
    op.execute("""
    CREATE TABLE ops.validation_result (
        candidate_id       bigint NOT NULL REFERENCES ops.fact_candidate ON DELETE CASCADE,
        check_name         text NOT NULL,
        validator_version  text NOT NULL,
        passed             boolean NOT NULL,
        severity           text NOT NULL CHECK (severity IN ('info', 'warning', 'error')),
        detail             jsonb NOT NULL DEFAULT '{}',
        checked_at         timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (candidate_id, check_name, validator_version)
    )""")


def downgrade() -> None:
    op.execute("DROP TABLE ops.validation_result")
    op.execute("DELETE FROM ops.metric WHERE metric_code = 'check.total_equity_and_liabilities'")
