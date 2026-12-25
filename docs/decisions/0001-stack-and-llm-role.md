# ADR-0001: Stack, versions and the role of the LLM

**Status:** Superseded by [ADR-0006](0006-static-snapshot-only.md) (accepted 2026-12-23)

## Context
The project must look and behave like a production data pipeline, run on a 16 GB laptop, and never present a number that is not traceable to a PDF page.

## Decision
- **Python 3.12** managed by **uv** (Airflow 3.4 excludes Python 3.15, the host default).
- **Airflow 3.4** with LocalExecutor: one machine, no Celery/Redis.
- **Postgres 18 + pgvector**: one database for facts, operations metadata and embeddings.
- **dbt-core 1.12 / dbt-postgres 1.11** for modeling, tests and docs.
- **FastAPI** for the API, **Next.js 16 + TypeScript** for the UI.
- PDF stack: **pdfplumber** (MIT) and **pypdfium2** for text, word bounding boxes and rendering; **ocrmypdf/Tesseract** inside a container, only for pages without usable text. PyMuPDF was rejected because of its AGPL licence.
- Versions are pinned in `uv.lock` / the pnpm lockfile; Docker images are pinned by tag or digest.

### Role of the LLM
- The LLM may **locate** values (extraction fallback) and **classify** questions into a typed `QueryPlan`.
- It may **never supply a number** to an answer. Extracted values must appear verbatim on the cited page (grounding check). Answers are formatted deterministically from SQL results.
- No free-form text-to-SQL. Each plan type maps to one fixed, parameterized query run by a read-only role.
- Default provider: **local Ollama** ($0). Providers sit behind one small interface and are chosen by environment variables.

## Consequences
- Fewer question shapes are supported than with free text-to-SQL. In exchange, every supported answer is auditable, and unsupported questions are refused instead of guessed.
- Local models are slower and weaker than hosted ones. The evaluation will measure the gap before any paid provider is considered.
