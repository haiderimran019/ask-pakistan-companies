# Architecture

Decisions and their reasons are in [decisions/](decisions/).

## Overview

```
data/manifest.csv ──► apc fetch ──► SHA-256 recorded in the manifest, PDF in data/cache/
                                    │
                                    ▼
                      apc snapshot: parse → statements → rules → validation checks
                                    │
                                    ▼
                      apps/web/src/data/snapshot.json (committed)
                                    │  push to main
                                    ▼
                      Next.js static site on Vercel (chart · table · source links · /coverage)
```

The public site is static. Each citation opens the company's own PDF at the printed page. Nothing runs at request time,
and there is no database, server or language model anywhere in the pipeline ([ADR-0006](decisions/0006-static-snapshot-only.md)).

**Repo layout:**
- `src/apc/`: the Python package. `ingest` (polite HTTP client, identity check, admitting reports), `parse`, `extract`,
  `validate`, `snapshot`, `manifest`, `cli`.
- `apps/web/`: the Next.js dashboard.
- `data/companies.csv` and `data/manifest.csv`, both committed. PDFs (`data/cache/`) and parsed pages (`data/parsed/`)
  are never committed.
- `docs/decisions/`, `docs/sources.md`, `docs/interview-notes.md`.

## Pipeline

1. **Fetch** (`apc fetch`, for rows with status `pending`)
   - Check robots.txt, and download at no more than 1 request every 3 seconds with an identifying User-Agent. Transient
     errors are retried with backoff; a whole download has a deadline and a size limit.
   - Keep the file only if the final URL is on the company's official host, the first pages name the company and the
     fiscal year end (and no later year end), and no other manifest row lists the same bytes.
   - Record `status=ingested`, `sha256`, `byte_size` and `downloaded_at` in the manifest, and keep the PDF in
     `data/cache/`.
   - A refused download (401, 403, robots.txt) marks the row `blocked`. A human downloads it and runs `apc add-file`.
2. **Parse**
   - pdfplumber gives every word with its bounding box, in PDF points with a top-left origin.
   - A page with too little text or a garbled text layer (a scan) keeps no words and records why. There is no OCR, so
     a statement on a scanned page shows as "not found".
   - Parsed pages are cached by SHA-256 and parser version in `data/parsed/`.
3. **Statements**
   - Find the statement of financial position, the profit-or-loss statement and the cash-flow statement. The title must
     sit in the heading area of a table-like page, not on an analysis or summary page.
   - Detect the unit header ("Rupees in '000") and tag each statement consolidated or unconsolidated.
4. **Rules**
   - Rebuild rows by position: the year header gives the column positions, and each number goes to the nearest column.
   - Label rules, limited to the right section, match rows to the metrics and the debt components. Numbers are parsed:
     `(1,234)` → -1234, `—` → 0.
   - An unlabelled total is accepted only if, in both years, it equals the sum of the subtotals above it.
5. **Validation checks** (`apc.validate.checks`, pure functions):

   | check              | what it catches                                          | severity  |
   |--------------------|----------------------------------------------------------|-----------|
   | unit_magnitude     | value outside a plausible PKR range (wrong unit scale)   | error     |
   | sign               | negative revenue, assets, cash or debt                   | error     |
   | duplicate          | two different values for one headline metric and column  | error     |
   | balance_identity   | total assets ≠ total equity and liabilities (±0.5%); a   | err/warn  |
   |                    | warning when no equity-and-liabilities total is found    |           |
   | cash_within_assets | cash larger than total assets                            | error     |
   | yoy_change         | unusual change between the two columns of one report     | warn/err  |
   | comparative        | next year's comparative differs from this year's figure: | info/warn |
   |                    | info if labelled restated, warning if not                |           |

   Any error → `quarantined`. Any warning, or a line flagged by the rules (a note, or an absent line) → `needs_review`.
   Otherwise → `validated`.
6. **Facts** (`apc.snapshot`)
   - Each fact is the current-year column of that year's own report.
   - Total debt counts only when all four components are printed.
   - A restatement shows only when every line behind the next year's comparative is validated.
   - Only validated facts carry a value. Every fact keeps its status, its citations and, if empty, the reason.

**Idempotency:** a rebuild from the same manifest and code gives the same facts. Each download is checked against
the recorded SHA-256, so a file changed at the source is refused rather than silently used. The snapshot records
the pipeline versions and the git commit it was built from.

## Metric definitions

All unconsolidated, in PKR, at or for the fiscal year ending 30 June.

| Metric | Definition |
|---|---|
| `revenue` | Revenue from contracts with customers, net of sales tax, excise duty, rebates and discounts (the "net sales" line) |
| `profit_after_tax` | Profit / (loss) for the year, after taxation |
| `total_debt` | Sum of the borrowing components in [ADR-0004](decisions/0004-total-debt-definition.md); each component is cited separately |
| `total_assets` | Total assets as stated on the statement of financial position |
| `cash` | Cash and bank balances as stated; short-term investments excluded |

## Testing

- Python: unit tests for every stage, including layouts from real reports rebuilt as synthetic pages
  (`tests/test_extract_layouts_at_scale.py`). `scripts/check.sh` runs lint, format check, tests and a secret scan.
- Web: lint, typecheck, static build, and Playwright end-to-end tests with axe accessibility checks (WCAG 2.1 AA).
- CI runs both on every push to `main` and on every pull request.
