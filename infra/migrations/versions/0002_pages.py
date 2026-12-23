"""ops.page: one row per parsed PDF page

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-23
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Words with bounding boxes live in the object store (parsed/<document>/<version>.json.gz);
    # the database keeps page text for search plus the metadata needed to audit parsing.
    op.execute("""
    CREATE TABLE ops.page (
        document_id     uuid NOT NULL REFERENCES ops.source_document ON DELETE CASCADE,
        page_no         integer NOT NULL CHECK (page_no > 0),
        width_pt        real NOT NULL CHECK (width_pt > 0),
        height_pt       real NOT NULL CHECK (height_pt > 0),
        text            text NOT NULL,
        text_source     text NOT NULL CHECK (text_source IN ('native', 'ocr', 'none')),
        word_count      integer NOT NULL CHECK (word_count >= 0),
        ocr_reason      text,
        ocr_confidence  real CHECK (ocr_confidence BETWEEN 0 AND 100),
        parser_version  text NOT NULL,
        parsed_at       timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (document_id, page_no)
    )""")
    op.execute("""
    ALTER TABLE ops.source_document
        ADD COLUMN parsed_object_key text,
        ADD COLUMN parser_version text""")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE ops.source_document DROP COLUMN parsed_object_key, DROP COLUMN parser_version"
    )
    op.execute("DROP TABLE ops.page")
