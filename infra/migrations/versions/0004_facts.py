"""ops.metric and ops.fact_candidate

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

METRICS = [
    # code, name, parent, statement, definition, sign_rule
    (
        "revenue",
        "Revenue",
        None,
        "profit_or_loss",
        "Net sales / revenue from contracts with customers, after sales tax, excise duty and "
        "discounts, as stated on the statement of profit or loss.",
        "positive",
    ),
    (
        "profit_after_tax",
        "Profit after tax",
        None,
        "profit_or_loss",
        "Profit or (loss) for the year after taxation, before other comprehensive income.",
        "any",
    ),
    (
        "total_assets",
        "Total assets",
        None,
        "balance_sheet",
        "Total assets as stated on the statement of financial position.",
        "positive",
    ),
    (
        "cash",
        "Cash and bank balances",
        None,
        "balance_sheet",
        "Cash and bank balances as stated; short-term investments excluded.",
        "non_negative",
    ),
    (
        "total_debt",
        "Total debt",
        None,
        "balance_sheet",
        "Sum of the debt components (ADR-0004). Computed, never extracted.",
        "non_negative",
    ),
    (
        "debt.long_term_financing",
        "Long-term financing (non-current)",
        "total_debt",
        "balance_sheet",
        "Non-current long-term financing, including TFCs, sukuk and loans from related "
        "parties or sponsors.",
        "non_negative",
    ),
    (
        "debt.current_portion_ltf",
        "Current portion of long-term financing",
        "total_debt",
        "balance_sheet",
        "Current portion or maturity of long-term financing.",
        "non_negative",
    ),
    (
        "debt.short_term_borrowings",
        "Short-term borrowings",
        "total_debt",
        "balance_sheet",
        "Running finance, export refinance, finance against imports, commercial paper.",
        "non_negative",
    ),
    (
        "debt.lease_liabilities",
        "Lease liabilities (IFRS 16)",
        "total_debt",
        "balance_sheet",
        "Lease liabilities, non-current plus current.",
        "non_negative",
    ),
]


def upgrade() -> None:
    op.execute("""
    CREATE TABLE ops.metric (
        metric_code     text PRIMARY KEY,
        name            text NOT NULL,
        parent_code     text REFERENCES ops.metric,
        statement_type  text NOT NULL,
        definition      text NOT NULL,
        sign_rule       text NOT NULL CHECK (sign_rule IN ('positive', 'non_negative', 'any'))
    )""")
    cols = ("metric_code", "name", "parent_code", "statement_type", "definition", "sign_rule")
    table = sa.table("metric", *(sa.column(c) for c in cols), schema="ops")
    op.bulk_insert(table, [dict(zip(cols, m, strict=True)) for m in METRICS])
    op.execute("""
    CREATE TABLE ops.fact_candidate (
        candidate_id      bigserial PRIMARY KEY,
        document_id       uuid NOT NULL REFERENCES ops.source_document ON DELETE CASCADE,
        company_id        smallint NOT NULL REFERENCES ops.company,
        metric_code       text NOT NULL REFERENCES ops.metric,
        fiscal_year       smallint NOT NULL,
        period_end        date NOT NULL,
        column_role       text NOT NULL CHECK (column_role IN ('current', 'prior')),
        basis             text NOT NULL CHECK (basis IN ('unconsolidated', 'consolidated')),
        statement_type    text NOT NULL,
        raw_label         text NOT NULL,
        raw_text          text NOT NULL,
        value_as_printed  numeric(24, 2) NOT NULL,
        unit_scale        integer NOT NULL CHECK (unit_scale IN (1, 1000, 1000000)),
        normalized_value  numeric(24, 2) NOT NULL,
        currency          char(3) NOT NULL DEFAULT 'PKR',
        restated_flag     boolean NOT NULL DEFAULT false,
        page_no           integer NOT NULL CHECK (page_no > 0),
        line_no           integer NOT NULL DEFAULT 0,
        bbox_x0           real,
        bbox_top          real,
        bbox_x1           real,
        bbox_bottom       real,
        extraction_method text NOT NULL,
        extractor_version text NOT NULL,
        confidence        real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
        status            text NOT NULL DEFAULT 'extracted'
                          CHECK (status IN ('extracted', 'needs_review', 'validated',
                                            'quarantined', 'superseded')),
        notes             text[] NOT NULL DEFAULT '{}',
        run_id            uuid REFERENCES ops.pipeline_run,
        created_at        timestamptz NOT NULL DEFAULT now(),
        CHECK (normalized_value = value_as_printed * unit_scale),
        CHECK ((bbox_x0 IS NULL) = (extraction_method = 'absent_line'))
    )""")
    # One candidate per printed cell and extractor version: re-runs replace, never duplicate.
    op.execute("""
    CREATE UNIQUE INDEX fact_candidate_natural_key ON ops.fact_candidate
        (document_id, metric_code, column_role, basis, extractor_version, page_no, line_no)""")
    op.execute(
        "CREATE INDEX fact_candidate_lookup ON ops.fact_candidate "
        "(company_id, metric_code, period_end, basis)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE ops.fact_candidate")
    op.execute("DROP TABLE ops.metric")
