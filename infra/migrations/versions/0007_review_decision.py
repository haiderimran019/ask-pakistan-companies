"""ops.review_decision: human approvals/rejections of flagged candidates

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-23
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keyed on the printed cell, not on candidate_id, so a decision survives re-extraction.
    # If the cell's text changes (new extractor reads it differently), the decision no
    # longer applies: raw_text is part of what was reviewed.
    op.execute("""
    CREATE TABLE ops.review_decision (
        document_id  uuid NOT NULL REFERENCES ops.source_document ON DELETE CASCADE,
        metric_code  text NOT NULL REFERENCES ops.metric,
        column_role  text NOT NULL CHECK (column_role IN ('current', 'prior')),
        page_no      integer NOT NULL,
        line_no      integer NOT NULL,
        raw_text     text NOT NULL,
        decision     text NOT NULL CHECK (decision IN ('approve', 'reject')),
        reviewer     text NOT NULL,
        note         text NOT NULL CHECK (length(note) > 0),
        decided_at   timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (document_id, metric_code, column_role, page_no, line_no)
    )""")


def downgrade() -> None:
    op.execute("DROP TABLE ops.review_decision")
