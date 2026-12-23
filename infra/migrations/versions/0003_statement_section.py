"""ops.statement_section: where each primary statement is, its basis and unit

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-23
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE ops.statement_section (
        document_id     uuid NOT NULL REFERENCES ops.source_document ON DELETE CASCADE,
        statement_type  text NOT NULL
                        CHECK (statement_type IN ('balance_sheet', 'profit_or_loss', 'cash_flow')),
        basis           text NOT NULL CHECK (basis IN ('unconsolidated', 'consolidated')),
        page_start      integer NOT NULL CHECK (page_start > 0),
        page_end        integer NOT NULL,
        unit_scale      integer CHECK (unit_scale IN (1, 1000, 1000000)),
        currency        char(3) NOT NULL DEFAULT 'PKR',
        heading         text NOT NULL,
        method          text NOT NULL,
        confidence      real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
        is_primary      boolean NOT NULL DEFAULT false,
        detected_at     timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (document_id, statement_type, basis, page_start),
        CHECK (page_end >= page_start)
    )""")
    # Extraction reads exactly one section per statement and basis.
    op.execute("""
    CREATE UNIQUE INDEX statement_section_one_primary
        ON ops.statement_section (document_id, statement_type, basis) WHERE is_primary""")


def downgrade() -> None:
    op.execute("DROP TABLE ops.statement_section")
