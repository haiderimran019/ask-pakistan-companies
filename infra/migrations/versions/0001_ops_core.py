"""ops schema: companies, source documents, pipeline runs, quarantine

Revision ID: 0001
Revises:
Create Date: 2026-12-23
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS ops")

    op.execute("""
    CREATE TABLE ops.company (
        company_id    smallserial PRIMARY KEY,
        ticker        text NOT NULL UNIQUE CHECK (ticker ~ '^[A-Z]{2,8}$'),
        legal_name    text NOT NULL,
        fy_end_month  smallint NOT NULL CHECK (fy_end_month BETWEEN 1 AND 12),
        website       text NOT NULL,
        psx_url       text NOT NULL,
        updated_at    timestamptz NOT NULL DEFAULT now()
    )""")

    op.execute("""
    CREATE TABLE ops.source_document (
        document_id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        company_id             smallint NOT NULL REFERENCES ops.company,
        fiscal_year            smallint NOT NULL CHECK (fiscal_year BETWEEN 2000 AND 2100),
        period_end             date NOT NULL,
        doc_type               text NOT NULL CHECK (doc_type IN ('annual_report')),
        source_url             text NOT NULL,
        final_url              text,
        acquired_via           text NOT NULL CHECK (acquired_via IN ('download', 'owner_provided')),
        sha256                 char(64) NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
        byte_size              bigint NOT NULL CHECK (byte_size > 0),
        page_count             integer CHECK (page_count > 0),
        object_key             text NOT NULL UNIQUE,
        downloaded_at          timestamptz NOT NULL,
        supersedes_document_id uuid REFERENCES ops.source_document,
        status                 text NOT NULL DEFAULT 'registered'
                               CHECK (status IN ('registered', 'parsed', 'extracted',
                                                 'loaded', 'failed', 'superseded')),
        created_at             timestamptz NOT NULL DEFAULT now(),
        updated_at             timestamptz NOT NULL DEFAULT now()
    )""")
    # Exactly one current (non-superseded) document per company, year and type.
    op.execute("""
    CREATE UNIQUE INDEX source_document_one_current
        ON ops.source_document (company_id, fiscal_year, doc_type)
        WHERE status <> 'superseded'""")
    op.execute("CREATE INDEX ON ops.source_document (supersedes_document_id)")

    op.execute("""
    CREATE TABLE ops.pipeline_run (
        run_id       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        dag_run_id   text,
        stage        text NOT NULL,
        document_id  uuid REFERENCES ops.source_document,
        subject      text,               -- e.g. 'PIOC/2026/annual_report' before a document exists
        started_at   timestamptz NOT NULL DEFAULT now(),
        finished_at  timestamptz,
        status       text NOT NULL DEFAULT 'running'
                     CHECK (status IN ('running', 'succeeded', 'skipped', 'failed')),
        detail       jsonb NOT NULL DEFAULT '{}'::jsonb,
        error        text,
        git_sha      text,
        config_hash  text
    )""")
    op.execute("CREATE INDEX ON ops.pipeline_run (document_id)")
    op.execute("CREATE INDEX ON ops.pipeline_run (stage, started_at DESC)")

    op.execute("""
    CREATE TABLE ops.quarantine (
        quarantine_id  bigserial PRIMARY KEY,
        stage          text NOT NULL,
        subject        text NOT NULL,     -- document id, candidate id or manifest key
        document_id    uuid REFERENCES ops.source_document,
        reason_code    text NOT NULL,
        detail         text NOT NULL,
        first_seen_at  timestamptz NOT NULL DEFAULT now(),
        last_seen_at   timestamptz NOT NULL DEFAULT now(),
        seen_count     integer NOT NULL DEFAULT 1,
        resolved_at    timestamptz,
        resolution     text
    )""")
    # Re-runs bump last_seen_at/seen_count instead of piling up duplicate open rows.
    op.execute("""
    CREATE UNIQUE INDEX quarantine_one_open
        ON ops.quarantine (stage, subject, reason_code)
        WHERE resolved_at IS NULL""")


def downgrade() -> None:
    op.execute("DROP SCHEMA ops CASCADE")
