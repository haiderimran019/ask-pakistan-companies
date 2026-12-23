"""Narrow apc_api's read access on the LLM spend ledger to the two columns the spend cap needs

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-23

0008 granted SELECT on all of ops.llm_call, which includes error text and document ids from
pipeline runs. The API only sums today's cost, so it gets created_at and cost_usd only.
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("REVOKE SELECT ON ops.llm_call FROM apc_api")
    op.execute("GRANT SELECT (created_at, cost_usd) ON ops.llm_call TO apc_api")


def downgrade() -> None:
    op.execute("REVOKE SELECT (created_at, cost_usd) ON ops.llm_call FROM apc_api")
    op.execute("GRANT SELECT ON ops.llm_call TO apc_api")
