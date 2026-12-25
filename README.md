# Ask Pakistan's Companies

A dashboard of PSX-listed cement companies' headline financials in which **every figure links to the page of the annual report it came from**. Each link opens the company's own PDF at that page.

**Status:** live dashboard on Vercel. 90 of 150 headline figures are validated from 24 annual reports (8 of 10 companies); Attock and Lucky reports are pending or blocked downloads.

## Problem

Pakistani listed companies publish their financials as long PDF annual reports. Comparing even five headline numbers across ten companies and three years means hunting through about 30 PDFs. Each report has its own layout, its own unit scale ("Rupees in '000" vs "Rs in million"), and both consolidated and unconsolidated statements. Generic chatbots answer such questions from memory and can't show where a number came from.

This project extracts a small, verified fact base, and shows only that:

- **Scope:** 10 cement companies × FY2024–FY2026 × 5 metrics (revenue, profit after tax, total debt, total assets, cash) = 150 facts, unconsolidated basis.
- Every figure is read by fixed rules from the printed statement and must pass every validation check. No figure comes from a language model.
- Every figure carries a citation: document, page, bounding box and the printed text.

## Live dashboard

**https://ask-pakistan-companies.vercel.app**

A static site on Vercel, built from `apps/web/src/data/snapshot.json`. There is no server or database at run time. Pages:

- **Dashboard** (`/`, `/metrics/<metric>`): one metric at a time, ranked for the latest year, with a table of every company and year.
- **Company** (`/companies/<ticker>`): all five metrics by year, the exact printed line behind each figure, and the source reports.
- **Coverage** (`/coverage`): which reports were read, which statements were found, and how many figures passed validation.

Only validated figures carry a value. A figure pending review, failing a check or not found is shown as empty, with its reason.

## How the data is built

```mermaid
flowchart LR
  M[data/manifest.csv<br/>URL per report] --> F[apc fetch<br/>polite download,<br/>identity check, SHA-256]
  F --> M
  M --> S[apc snapshot<br/>parse → statements →<br/>rules → validation checks]
  S --> J[snapshot.json<br/>validated facts + citations]
  J --> W[Next.js static site<br/>on Vercel]
```

1. **Add a report:** put its official URL in `data/manifest.csv` with status `pending`, then run `uv run apc fetch`. The report is kept only if it comes from the company's official host and its first pages name the company and the fiscal year end. Its SHA-256 is then recorded in the manifest.
2. **Build:** `uv run apc snapshot` reads every recorded report, checks each download against its SHA-256, and writes `apps/web/src/data/snapshot.json`.
3. **Publish:** commit and push the JSON. A push to `main` redeploys the site.

```bash
uv run apc fetch          # admit pending reports (exit 3 if a download was refused)
uv run apc snapshot       # rebuild the dashboard's data
git add data/manifest.csv apps/web/src/data/snapshot.json
git commit -m "data: refresh snapshot" && git push
```

If a site refuses automated downloads, the row is marked `blocked`. Download the file by hand and run `uv run apc add-file --ticker LUCK --fiscal-year 2026 --path report.pdf`.

Downloads are cached in `data/cache/` and parsed pages in `data/parsed/` (both gitignored), so a rebuild takes seconds. Details: [docs/architecture.md](docs/architecture.md). Decisions: [docs/decisions/](docs/decisions/).

## Local setup

Requirements: [uv](https://docs.astral.sh/uv/) for the pipeline; Node 22 and pnpm (via corepack) for the site.

```bash
uv sync                       # Python 3.12 + dependencies
uv run pre-commit install     # lint, tests and secret scan on commit/push
scripts/check.sh              # everything CI runs for Python

cd apps/web && corepack enable && pnpm install
pnpm dev                      # http://localhost:3000
pnpm build && pnpm test:e2e   # static build, then end-to-end and accessibility tests
```

## Data model

`snapshot.json` holds `companies`, `documents` (one per annual report, with status and the pages where each statement was found) and `facts` (company × fiscal year × metric, with status, value in PKR and citations). The definition of total debt is in [ADR-0004](docs/decisions/0004-total-debt-definition.md); the reporting basis in [ADR-0003](docs/decisions/0003-reporting-basis-and-canonical-value.md).

## Data sources and rules

- Official sources only: PSX Data Portal filings, with company investor-relations pages as fallback ([docs/sources.md](docs/sources.md)).
- Polite downloading: robots.txt respected, at most one request every 3 seconds, identifying User-Agent. A refused download is never retried around; a human supplies the file.
- PDFs and secrets are never committed. `data/manifest.csv` records URL, SHA-256 and download date for each file.

## Results

Coverage from the current snapshot: 90 of 150 figures validated, 24 need review, 36 not found (6 reports unavailable). Accuracy against hand-labelled values is not measured in this version.

## Costs

$0: the site is static on Vercel's free tier and the pipeline runs locally with no paid services.

## Trade-offs, limitations, what broke

See [docs/decisions/](docs/decisions/) (especially [ADR-0006](docs/decisions/0006-static-snapshot-only.md)) and [docs/interview-notes.md](docs/interview-notes.md).
