# Ask Pakistan's Companies

A dashboard of PSX-listed cement companies' headline financials in which **every figure links to the page of the annual report it came from**. Each link opens the company's own PDF at that page.

**Status:** live dashboard on Vercel. 90 of 150 headline figures are validated from 24 annual reports (8 of 10 companies); Attock and Lucky reports are pending or blocked downloads.

## Problem

Pakistani listed companies publish their financials as long PDF annual reports. Comparing even five headline numbers across ten companies and three years means hunting through about 30 PDFs. Each report has its own layout, its own unit scale ("Rupees in '000" vs "Rs in million"), and both consolidated and unconsolidated statements. Generic chatbots answer such questions from memory and can't show where a number came from.

This project extracts a small, verified fact base, and answers only from it:

- **Scope:** 10 cement companies × FY2024–FY2026 × 5 metrics (revenue, profit after tax, total debt, total assets, cash) = 150 facts, unconsolidated basis.
- Numeric answers come from validated facts via fixed, parameterized, read-only SQL. They never come from an LLM or from vector search.
- Every number carries a citation: document, page and bounding box.

## Live dashboard

**https://ask-pakistan-companies.vercel.app**

A static site on Vercel, built from `apps/web/src/data/snapshot.json`. There is no server or database at run time. Pages:

- **Dashboard** (`/`, `/metrics/<metric>`): one metric at a time, ranked for the latest year, with a table of every company and year.
- **Company** (`/companies/<ticker>`): all five metrics by year, the exact printed line behind each figure, and the source reports.
- **Coverage** (`/coverage`): which reports were read, which statements were found, and how many figures passed validation.

Only validated figures carry a value. A figure pending review, failing a check or not found is shown as empty, with its reason.

### Refreshing the data

```bash
uv run apc snapshot      # polite downloads, SHA-256 checked against data/manifest.csv
git add apps/web/src/data/snapshot.json && git commit -m "data: refresh snapshot" && git push
```

`apc snapshot` runs the same parse, statement detection, rules and validation checks as the pipeline, without Postgres, MinIO or an LLM. Downloads are cached in `data/cache/` and parsed pages in `data/parsed/` (both gitignored). A push to `main` redeploys the site.

## Architecture

```mermaid
flowchart LR
  M[manifest.csv] --> I[ingest<br/>hash, immutable]
  I --> S[(MinIO<br/>raw/ parsed/)]
  I --> P[parse<br/>text + bboxes,<br/>OCR only if needed]
  P --> X[extract<br/>rules → LLM fallback<br/>+ grounding check]
  X --> V[validate]
  V -->|pass| L[(Postgres ops.*)]
  V -->|fail| Q[(quarantine)]
  L --> D[dbt → analytics.*]
  P --> N[narrative chunks → pgvector]
  D --> A[FastAPI<br/>read-only role, local]
  N --> A
  V --> S[apc snapshot<br/>validated facts → JSON]
  S --> W[Next.js dashboard on Vercel<br/>chart · table · source links · /coverage]
  subgraph Airflow 3
    I
    P
    X
    V
    L
    D
    N
  end
```

Details: [docs/architecture.md](docs/architecture.md). Decisions: [docs/decisions/](docs/decisions/).

## Local setup

Requirements: Docker (Compose v2), [uv](https://docs.astral.sh/uv/), and optionally [Ollama](https://ollama.com) for the local LLM.

```bash
cp .env.example .env          # then replace every change-me value
docker compose up -d          # Postgres 18 + pgvector, MinIO (localhost only)
uv sync                       # Python 3.12 + dependencies
uv run apc db-upgrade         # apply database migrations
uv run pre-commit install     # lint, tests and secret scan on commit/push
scripts/check.sh              # everything CI runs
```

## Data model

See [docs/architecture.md](docs/architecture.md#database-schema). In short: `ops.*` holds documents, pages, fact candidates, validation results and quarantine. dbt builds `analytics.fct_financial_fact` (grain: company × fiscal year × metric × basis).

The definition of total debt is in [ADR-0004](docs/decisions/0004-total-debt-definition.md).

## Data sources and rules

- Official sources only: PSX Data Portal filings, with company investor-relations pages as fallback ([docs/sources.md](docs/sources.md)).
- Polite downloading: robots.txt respected, at most one request every 3 seconds, identifying User-Agent. If a download is blocked, the pipeline stops and asks a human.
- PDFs and secrets are never committed. `data/manifest.csv` records URL, SHA-256 and download date for each file.

## Results

_No measurements yet._ To be filled from real evaluation runs in Milestone 6: extraction accuracy, coverage, citation correctness, answer accuracy, refusal accuracy, p50/p95 latency, cost. Results come from a held-out split by company.

## Costs

The default LLM and embeddings run locally with Ollama ($0). Hosted providers are optional and capped by `DAILY_SPEND_CAP_USD`. Measured costs will be reported here.

## Trade-offs, limitations, what broke

Recorded as the project progresses. See [docs/decisions/](docs/decisions/) and [docs/interview-notes.md](docs/interview-notes.md).
