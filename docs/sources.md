# Sources

The source of truth is [`data/manifest.csv`](../data/manifest.csv): one row per annual report with company, fiscal year, official URL, SHA-256 and download date. Companies, with their official domains and the names used for the identity check, are in [`data/companies.csv`](../data/companies.csv).

## Allowed hosts

A manifest URL must be on one of these, or validation fails:
- PSX: `dps.psx.com.pk`, `financials.psx.com.pk`
- the company's own domain or a subdomain (e.g. `assets.lucky-cement.com`)
- an extra official domain listed for the company (`falconcement.com.pk`: attockcement.com redirects there)

## How the URLs were found (2026-12-23)

| Source | Used for | Notes |
|---|---|---|
| Company report pages | LUCK, DGKC, KOHC, PIOC, POWER (all years); BWCL, CHCC FY2026/FY2025 | Listing pages fetched once, robots.txt checked, 3 s between requests |
| PSX company pages | FY2026 for ACPL, FCCL, MLCF | `dps.psx.com.pk/company/<TICKER>` shows the latest filings |
| Web search → PSX document IDs | the remaining years | Marked "search lead" in the manifest. Not trusted until the identity check passes |

## What we found and how we respected it

- **PSX announcements search** (`POST /announcements`) returns **403** to scripted requests, and the page uses reCAPTCHA. We treat that as a block: no workaround is attempted, and only plain public document links are used.
- **Fauji Cement** (`fccl.com.pk`): robots.txt disallows its investor-relations pages, so those pages are not crawled. FCCL reports come from PSX.
- **Cherat** and **Kohat** serve an incomplete TLS certificate chain. Browsers and macOS accept it; Python's bundled CA store does not. The downloader keeps verification on and uses the operating-system trust store; see `apc.ingest.http`.
- **Attock Cement**'s domain redirects to `falconcement.com.pk`. A search result mentions a name-change notice, so the company may be rebranding. The legal name stays as listed on PSX until a filing confirms otherwise.

## Identity check

Search-derived links can point to the wrong filing. Before `apc fetch` records a downloaded PDF, its first pages must mention one of the company's names (`aliases` in `companies.csv`) and the fiscal year end, and no later year end. If the check fails, the reason is printed and nothing is recorded or cached. A scanned report whose first pages have no text can be recorded by hand with `apc add-file --skip-identity-check`.
