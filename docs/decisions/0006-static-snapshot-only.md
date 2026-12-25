# ADR-0006: A static snapshot is the whole product

**Status:** Accepted (2026-12-25). Supersedes [ADR-0001](0001-stack-and-llm-role.md), [ADR-0002](0002-object-store-minio-pinned.md) and [ADR-0005](0005-llm-fallback-grounding.md).

## Context
The project was built as a full pipeline: Airflow, Postgres with pgvector, MinIO, dbt, a FastAPI question-answering service and an LLM. The public site became a static Next.js dashboard built from `apc snapshot`, which runs parse, statement detection, rules and validation checks directly on the PDFs. Nothing deployed used the database stack, and keeping it meant Docker services, migrations, secrets and two code paths for the same facts.

## Decision
- The dashboard's data is `apps/web/src/data/snapshot.json`, built by `apc snapshot` and committed. The site is static on Vercel.
- New reports enter through `apc fetch` (polite download, official-host and identity checks, SHA-256 recorded in `data/manifest.csv`) or `apc add-file` for a blocked download.
- Removed: Airflow DAG, Postgres schema and migrations, MinIO storage, dbt models, the FastAPI service, free-text question answering, the narrative index, the LLM fallback in extraction, OCR, the human review queue and the evaluation harness. They remain in git history before this ADR.

## Consequences
- $0 to run, no secrets, and one code path from PDF to page. A rebuild from the cache takes seconds.
- No free-text questions: the dashboard answers only the comparisons it shows.
- Rows the rules can't resolve stay empty with a reason; there is no LLM fallback to pick them. There is no review queue, so a `needs_review` figure stays empty until the rules or the report change.
- Scanned pages are not read (no OCR); their statements show as "not found".
- Extraction accuracy against hand-labelled values is no longer measured; only coverage and the validation checks are.
