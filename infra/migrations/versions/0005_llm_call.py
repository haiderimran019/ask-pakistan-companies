"""ops.llm_call: every LLM and embedding call, for spend caps and the health page

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-23
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE ops.llm_call (
        call_id      bigserial PRIMARY KEY,
        created_at   timestamptz NOT NULL DEFAULT now(),
        purpose      text NOT NULL,
        provider     text NOT NULL,
        model        text NOT NULL,
        tokens_in    integer NOT NULL DEFAULT 0 CHECK (tokens_in >= 0),
        tokens_out   integer NOT NULL DEFAULT 0 CHECK (tokens_out >= 0),
        cost_usd     numeric(12, 6) NOT NULL DEFAULT 0 CHECK (cost_usd >= 0),
        latency_ms   integer NOT NULL DEFAULT 0,
        status       text NOT NULL
                     CHECK (status IN ('ok', 'invalid_output', 'error', 'refused_cap')),
        error        text,
        document_id  uuid REFERENCES ops.source_document ON DELETE SET NULL
    )""")
    op.execute("CREATE INDEX llm_call_created_at ON ops.llm_call (created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE ops.llm_call")
