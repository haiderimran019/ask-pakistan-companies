# Architecture

This describes the target design, which is built milestone by milestone. Decisions and their reasons are in [decisions/](decisions/).

## Pipeline and services

```
            ┌───────────── Airflow 3.4 (LocalExecutor) ─────────────┐
manifest →  │ ingest → parse → extract → validate → load → dbt build │ → index narrative
  .csv      │   │        │        │          │         │            │
            └───┼────────┼────────┼──────────┼─────────┼────────────┘
                ▼        ▼        ▼          ▼         ▼
       S3 store (raw/ parsed/)   Postgres 18 + pgvector
       immutable PDFs by sha256  ops.* (pipeline writes)  analytics.* (dbt)
                                                     │ read-only role
                                        FastAPI ─────┘  ← LLM/embeddings (configurable, local)

  apc snapshot: the same parse → rules → validate, without the database
       │  apps/web/src/data/snapshot.json
       ▼
  Next.js static dashboard on Vercel (chart · table · source links · /coverage)
```

The public site is static: `apc snapshot` writes the validated facts and their citations to JSON, the dashboard
is built from it, and each citation opens the company's own PDF at the printed page. The FastAPI service and the
question-answering flow remain a local pipeline and are not deployed.

**Repo layout:** `src/apc/` holds one Python package with modules `ingest, parse, extract, validate, store, index, qa, llm, api`. The rest:
- `dags/`, `dbt/`, `apps/web/`
- `infra/` (compose, Dockerfiles, Alembic migrations), `eval/`
- `data/manifest.csv`, which is committed; the PDFs are never committed.
- `docs/decisions/`, `docs/interview-notes.md`

**Pipeline stages:** each stage is a plain Python function with a CLI (`apc ingest|parse|extract|validate|load --document <id>`), so it runs and tests without Airflow. Airflow only orchestrates.

1. **Ingest**
   - Read `manifest.csv`, check robots.txt, and download at no more than 1 request every 3 seconds with an identifying User-Agent.
   - Retry with backoff.
   - Store each file at `raw/{ticker}/{fy}/{sha256}.pdf`, never overwritten. A known hash is skipped. A new hash for the same (company, FY) creates a new document version that points to the one it supersedes.
   - If a download is blocked, the pipeline stops and asks you.
2. **Parse**
   - pdfplumber produces words with bounding boxes, plus tables.
   - pypdfium2 renders pages.
   - A page is OCR'd (ocrmypdf/Tesseract inside the container) only if it has fewer than N characters of native text or the text is garbled.
   - Output is per-page JSON in `parsed/`.
3. **Extract**
   - Find the statement of financial position, profit-or-loss statement and cash-flow statement, and tag each one consolidated or unconsolidated.
   - Detect the unit header ("Rupees in '000").
   - Rules match row labels to the metrics and debt components, then parse numbers: `(1,234)` → -1234, `—` → 0.
   - **LLM fallback** runs only for unresolved items. Its output must pass JSON-schema validation and a **grounding check**: the raw text must appear verbatim on the cited page, near the cited bounding box. Otherwise the item is quarantined.
4. **Validate** (checks are recorded per candidate fact):
   - unit-scale magnitude
   - sign rules
   - duplicates
   - missing values
   - year-over-year change above a threshold (warn, or quarantine above a hard threshold)
   - assets = equity + liabilities (±0.5%)
   - the current-year figure matches the prior-year comparative in the next year's report (detects restatements)
   - debt components add up to the stated subtotals
5. **Quarantine:** every failure becomes a row with `stage`, `reason_code` and `detail`. Nothing is dropped silently, and the dashboard's `/coverage` page shows each figure's status and reason.
6. **Model (dbt):** staging → dimensions → `fct_financial_fact`, with tests and docs.
7. **Index:** narrative pages (directors' report, chairman's review) are split into chunks with document, page and section metadata, then embedded into pgvector (HNSW).

**Idempotency:**
- Natural keys plus upserts throughout: document by `sha256`; candidate by (document, metric, period, basis, extractor_version).
- Each run is tagged with `run_id`, git SHA and config hash.
- Backfills are an Airflow parameter (`fiscal_years`, `tickers`). Single-document reprocessing is a `document_id` parameter.

**Question answering (no text-to-SQL):**
1. A router sorts each question into **numeric**, **narrative** or **unanswerable**.
2. A numeric question becomes a **QueryPlan** JSON whose enums are limited to known companies, metrics, years and basis. Rules handle it first; the LLM is a fallback. Plan types:
   - `lookup(company, metric, year)`
   - `compare(metric, companies, years)`
   - `change_filter([{metric, direction, from_year, to_year}])`, which covers the example question
   - `rank(metric, year)`
3. Each plan type maps to **one fixed, parameterized SQL template** run as `app_reader`, with `default_transaction_read_only=on` and a `statement_timeout`.
4. A deterministic formatter writes the answer text. The LLM never writes numbers.
5. Each table cell carries a citation (document, page, bounding box).
6. Missing or conflicting facts are reported explicitly. The app answers "not available" rather than guessing.
7. **Narrative questions:** top-k chunks go to the LLM inside `<untrusted_document>` delimiters, with a system rule that their contents are data, not instructions. Every sentence must cite a chunk ID, and a citation to a chunk that wasn't retrieved is rejected.
8. **Guards:**
   - question limited to 500 characters
   - per-IP token-bucket rate limit
   - timeouts on DB, LLM and request
   - a daily USD spending cap computed from token counts (requests are refused once it's hit)
   - every query logged to `ops.query_log` with route, latency and cost

**LLM and embeddings:** one small `LLMClient` protocol with adapters for an OpenAI-compatible API (which covers Ollama, OpenAI and other hosted gateways) and Anthropic, selected by environment variables. The default is local Ollama ($0). Embedding model and dimension are config; the default is `nomic-embed-text` (768 dimensions).

## Database schema

**`ops` schema** (pipeline-owned, Alembic migrations):
- `company(company_id PK, ticker UNIQUE, legal_name, fy_end_month, website, psx_url)`, seeded from `data/companies.csv`
- `source_document(document_id uuid PK, company_id FK, fiscal_year, period_end date, doc_type, source_url, sha256 UNIQUE, byte_size, page_count, downloaded_at, object_key, supersedes_document_id FK NULL, status)`
- `pipeline_run(run_id PK, dag_run_id, stage, document_id FK, started_at, finished_at, status, error, git_sha, config_hash)`
- `page(document_id, page_no, width_pt, height_pt, text, text_source {native|ocr}, ocr_confidence, is_narrative)`, PK (document_id, page_no)
- `statement_section(document_id, statement_type, basis {consolidated|unconsolidated}, page_start, page_end, unit_scale, currency, method, confidence)`
- `fact_candidate` — one row per extracted value:
  - identity: `candidate_id PK, document_id FK, company_id FK, metric_code FK→metric, period_end date, fiscal_year, column_role {current|prior}, basis`
  - value: `raw_label, raw_text, normalized_value numeric(20,2) (value in PKR units), currency, unit_scale, restated_flag`
  - location: `page_no, bbox (x0, top, x1, bottom in PDF points, top-left origin)`
  - provenance and status: `extraction_method {rule:<id>|llm:<model>}, extractor_version, confidence, status {validated|quarantined|superseded}, run_id`
  - unique key: (document_id, metric_code, period_end, basis, extractor_version)
- `metric(metric_code PK, name, parent_code NULL, definition, sign_rule)`: the 5 headline metrics, plus debt components as children of `total_debt`
- `validation_result(candidate_id FK, check_name, passed, severity, details jsonb)`
- `quarantine(quarantine_id PK, stage, document_id, candidate_id NULL, reason_code, detail, created_at, resolved_at, resolution)`
- `narrative_chunk(chunk_id PK, document_id, page_no, section, text, content_sha UNIQUE, embedding vector(768), embedding_model)` with an HNSW cosine index
- `query_log(query_id, created_at, question_trunc, route, plan jsonb, template_id, latency_ms, tokens_in, tokens_out, cost_usd, status, ip_hash)`
- `eval_run(eval_run_id, split, git_sha, created_at, metrics jsonb)`, `eval_item_result(...)`

**`analytics` schema** (dbt):
- `stg_*` views
- `dim_company`, `dim_fiscal_period`, `dim_metric`, `dim_document`
- `fct_financial_fact` — grain: company × fiscal_year × metric × basis.
  - The canonical value is the one in **that year's own annual report** (`column_role='current'`).
  - When a later report restates it, `restated_flag` is set and the restated value plus its citation appear alongside.
  - Only `validated` candidates are included.
- `fct_fact_versions`: every validated candidate, for audit
- `mart_qa_facts`: a wide view the API's templates read
- Tests: unique grain, not_null, accepted_values, relationships, a single basis per comparison view, a balance-sheet identity test, and debt components summing to `total_debt`.

### Metric definitions
All unconsolidated, in PKR, at or for the fiscal year ending 30 June.

| Metric | Definition |
|---|---|
| `revenue` | Revenue from contracts with customers, net of sales tax, excise duty, rebates and discounts (the "net sales" line) |
| `profit_after_tax` | Profit / (loss) for the year, after taxation |
| `total_debt` | Sum of the borrowing components in [ADR-0004](decisions/0004-total-debt-definition.md); each component is stored as its own fact |
| `total_assets` | Total assets as stated on the statement of financial position |
| `cash` | Cash and bank balances as stated; short-term investments excluded |
