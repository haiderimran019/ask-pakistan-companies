"""API support: query log, narrative chunks (pgvector) and least-privilege API roles

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-23

Roles are cluster-wide, so they are created only if missing and never dropped here; their
passwords are set by `apc db-upgrade` from settings, never stored in a migration.
- apc_reader: SELECT on the analytics marts and the few ops columns the API shows; every
  session is read-only with a statement timeout. Answers are computed only through it.
- apc_api: may append to the query log and the LLM spend ledger, nothing else.
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

EMBEDDING_DIM = 768  # nomic-embed-text; changing the model means a new migration


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute("""
        CREATE TABLE ops.query_log (
            query_id    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            created_at  timestamptz NOT NULL DEFAULT now(),
            question    text NOT NULL CHECK (length(question) <= 2000),
            route       text NOT NULL
                        CHECK (route IN ('numeric', 'narrative', 'unanswerable', 'rejected')),
            plan        jsonb,
            status      text NOT NULL
                        CHECK (status IN ('answered', 'partial', 'refused', 'error')),
            latency_ms  integer NOT NULL CHECK (latency_ms >= 0),
            tokens_in   integer NOT NULL DEFAULT 0,
            tokens_out  integer NOT NULL DEFAULT 0,
            cost_usd    numeric(12, 6) NOT NULL DEFAULT 0,
            client_hash text,
            error       text
        )""")
    op.execute("CREATE INDEX ON ops.query_log (created_at DESC)")

    op.execute(f"""
        CREATE TABLE ops.narrative_chunk (
            chunk_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id     uuid NOT NULL REFERENCES ops.source_document ON DELETE CASCADE,
            page_no         integer NOT NULL CHECK (page_no >= 1),
            chunk_index     integer NOT NULL CHECK (chunk_index >= 0),
            section         text NOT NULL,
            text            text NOT NULL CHECK (length(text) BETWEEN 1 AND 4000),
            content_sha     text NOT NULL,
            embedding       vector({EMBEDDING_DIM}) NOT NULL,
            embedding_model text NOT NULL,
            created_at      timestamptz NOT NULL DEFAULT now(),
            UNIQUE (document_id, page_no, chunk_index, embedding_model)
        )""")
    op.execute(
        "CREATE INDEX narrative_chunk_embedding_hnsw ON ops.narrative_chunk "
        "USING hnsw (embedding vector_cosine_ops)"
    )
    op.execute("CREATE INDEX ON ops.narrative_chunk (document_id)")

    for role in ("apc_reader", "apc_api"):
        op.execute(f"""
            DO $$ BEGIN
              IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{role}') THEN
                CREATE ROLE {role} NOLOGIN;
              END IF;
            END $$""")
    op.execute("ALTER ROLE apc_reader SET default_transaction_read_only = on")
    op.execute("ALTER ROLE apc_reader SET statement_timeout = '3s'")
    op.execute("ALTER ROLE apc_api SET statement_timeout = '3s'")
    for role in ("apc_reader", "apc_api"):
        op.execute(f"ALTER ROLE {role} SET idle_in_transaction_session_timeout = '10s'")

    # dbt (running as the owner) creates the analytics tables; default privileges make every
    # table it (re)creates readable without re-granting after each build.
    op.execute("CREATE SCHEMA IF NOT EXISTS analytics")
    op.execute("GRANT USAGE ON SCHEMA analytics TO apc_reader")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA analytics TO apc_reader")
    op.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA analytics GRANT SELECT ON TABLES TO apc_reader")

    op.execute("GRANT USAGE ON SCHEMA ops TO apc_reader, apc_api")
    op.execute("GRANT SELECT ON ops.narrative_chunk TO apc_reader")
    # Public health page: counts only, so no free-text detail columns are granted.
    op.execute("""GRANT SELECT (document_id, company_id, fiscal_year, status, page_count,
                                 downloaded_at)
                  ON ops.source_document TO apc_reader""")
    op.execute("""GRANT SELECT (quarantine_id, stage, reason_code, first_seen_at, resolved_at)
                  ON ops.quarantine TO apc_reader""")
    op.execute("""GRANT SELECT (created_at, route, status, latency_ms, cost_usd)
                  ON ops.query_log TO apc_reader""")
    op.execute("GRANT INSERT ON ops.query_log TO apc_api")
    op.execute("GRANT SELECT, INSERT ON ops.llm_call TO apc_api")
    op.execute("GRANT USAGE ON SEQUENCE ops.llm_call_call_id_seq TO apc_api")


def downgrade() -> None:
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA ops FROM apc_reader, apc_api")
    op.execute("REVOKE ALL ON ALL SEQUENCES IN SCHEMA ops FROM apc_reader, apc_api")
    op.execute("REVOKE ALL ON SCHEMA ops FROM apc_reader, apc_api")
    op.execute(
        "ALTER DEFAULT PRIVILEGES IN SCHEMA analytics REVOKE SELECT ON TABLES FROM apc_reader"
    )
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA analytics FROM apc_reader")
    op.execute("REVOKE ALL ON SCHEMA analytics FROM apc_reader")
    op.execute("DROP TABLE ops.narrative_chunk")
    op.execute("DROP TABLE ops.query_log")
