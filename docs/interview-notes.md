# Interview notes

Plain-language explanations of the key decisions, written so I can explain this project in an interview. New notes are added after each milestone.

Each section describes the project as it was at that milestone. Milestone 8 removed the database, Airflow, dbt, the LLM, OCR and the question-answering API ([ADR-0006](decisions/0006-static-snapshot-only.md)), so earlier answers about those parts are history.

## Milestone 0: plan, scaffold, CI

**Why not let an LLM answer the financial questions directly?**
An LLM can produce a plausible number with no source. Here the LLM may help *find* a value or *classify* a question, but the number in an answer always comes from a database row. That row was extracted from a specific PDF page, passed validation, and carries the page and bounding box. If a number can't be traced, it isn't shown.

**Why no text-to-SQL?**
Free-form generated SQL is hard to secure and hard to test. Instead the question becomes a small typed plan (`lookup`, `compare`, `change_filter`, `rank`), and each plan type runs one fixed, parameterized query under a read-only database role. Fewer question shapes, but every answer path has a unit test.

**Why only the unconsolidated basis?**
Group (consolidated) figures can include very different businesses. Lucky Cement's include chemicals and car manufacturing. Mixing bases in one comparison would be an apples-to-oranges error, so the basis is stored on every fact and every query filters on one basis (ADR-0003).

**Why store a SHA-256 for every PDF?**
The hash identifies a file's exact bytes. Re-running ingestion skips files already seen, which makes it idempotent. If a company re-uploads a corrected report, it gets a new hash and becomes a new version. The original is never overwritten.

**Why split evaluation by company, not randomly?**
If tuning sees a company's FY2024 report, its FY2025 layout is almost identical, so a random split would leak. Holding out whole companies measures how the extractor handles layouts it hasn't seen.

**Supply-chain hygiene in CI:**
GitHub Actions are pinned to commit SHAs, the token is read-only, and a secret scan runs on every push.

**What changed from the original plan:**
MinIO's community edition was archived upstream in February 2026. MinIO is kept but pinned, and the code uses only the generic S3 API, so the store can be swapped (ADR-0002).

## Milestone 1: manifest and ingestion

**How does ingestion stay idempotent?**
Each PDF is stored under its SHA-256 (`raw/{ticker}/{fy}/{sha}.pdf`) and written once: the same bytes are a no-op, and different bytes under the same key are refused. The file is written to storage *before* the database row, so a crash in between leaves an orphan object that the next run adopts, never a row pointing at nothing. A changed file gets a new hash and a new document version that points to the one it supersedes.

**How do you know a downloaded PDF is the right report?**
Search results and portals mislabel files. Before registering, the first pages must name the company and the fiscal year-end. If they mention a *later* reporting period ("year ended June 30, 2026" in a file meant to be FY2025), the file is rejected. Forward-looking dates don't count: Bestway's FY2024 report appoints auditors "for the year ending June 30, 2025", and treating that as evidence of a newer report was a real false positive we hit and fixed. Scanned reports with no text layer get OCR on their cover pages.

**What happens to failures?**
Nothing is dropped. Every failure becomes a quarantine row with a reason code (`download_blocked`, `not_a_pdf`, `identity_mismatch`, ...), and re-runs bump a counter instead of piling up duplicates. Rejected bytes are kept under `quarantine/` with their provenance (source URL, download time). So once the identity check was fixed, the files could be re-checked without downloading them again.

**Being a polite crawler:**
The crawler reads robots.txt, waits at least 3 seconds between requests to a host, and retries only on 429/5xx, honouring Retry-After. A 401/403 means stop and ask a human. There's a whole-download deadline, because one government portal sent bytes so slowly that a download stalled for 24 minutes.

## Milestone 2: parse and extract one report

**How do you find the numbers in a 226-page PDF?**
1. pdfplumber gives every word with its bounding box.
2. A page counts as a primary statement only if the title sits in the heading area, the page is table-like, and it isn't an analysis or summary page. Annual reports repeat "statement of financial position" dozens of times.
3. The statement's rows are rebuilt by *position*: the "2026  2025" header line gives the column positions, and each number goes to the nearest column.
4. Label rules, limited to the right section, map rows to metrics.

**What broke on the first real report?**
Everything, at first: zero facts. The synthetic tests had all passed. The report printed "Rupees" under each year column instead of "Rupees in '000". The page title's year cut the header region short. A compliance table titled "Balance Sheet" won the tie for primary statement. And the balance sheet had no "Total assets" label, only an unlabelled total. Each fix got a regression test. The lesson: test on real documents early.

**How can you trust an unlabelled total?**
By arithmetic. The row is accepted only if, in both years, it equals exactly the sum of the asset subtotals above it. The end-to-end test then checks that it equals the other side's total (equity plus liabilities), so the balance sheet balances.

**How is the LLM kept honest?** See ADR-0005. It may pick a row, but the number comes from the parsed cell; the echo must match; every LLM pick goes to review.

**Why doesn't the end-to-end test assert the extracted values?**
The gold values are labelled by a human, and showing predictions first would bias the labelling. So the test checks the report against itself: both columns are found by rules, every box holds the cited word, the balance sheet balances, and a re-run changes nothing.

## Milestone 7: a static dashboard on Vercel

**Why a static dashboard instead of deploying the question-answering app?**
The answers need Postgres, pgvector and an LLM. Hosting those costs money every month and needs secrets. Most visitors want the comparison table anyway. So the public site ships only what can't go wrong: validated facts, baked into a JSON file at build time, with no server or database. (The question-answering flow stayed local until Milestone 8 removed it.)

**How is the snapshot built without the database?**
`apc snapshot` calls the pipeline's own functions (parse, statement detection, rules, validation checks) on each PDF. Then it groups the facts the way the dbt model did: the current-year column of each year's own report; total debt only when all four components are printed; a restatement only when the next year's comparative is fully validated. Each download is checked against the SHA-256 recorded at ingestion, so a changed file is refused rather than silently used.

**Why are some cells empty?**
A value is shown only when every check passed. A line that needs review, failed a check or wasn't found is shown empty with its reason, and still links to where to look. An empty cell is honest; a guessed number isn't.

**Why link to the company's PDF instead of showing the page?**
The reports aren't redistributed. Each citation opens the original file at `#page=N` and shows the exact printed text and label, so anyone can check the figure in the source.

## Milestone 8: cutting to what ships

**Why delete the database, Airflow, dbt and the question-answering API?**
Nothing deployed used them. The live site is built from `apc snapshot`, which runs the same parse, rules and checks straight on the PDFs. Keeping the rest meant Docker services, migrations, secrets and a second code path that could disagree with the first. See ADR-0006.

**How do you know the cut didn't change the data?**
The snapshot was rebuilt with the trimmed code and compared with the committed one: identical apart from the build time and commit. Pages were also re-parsed from the PDFs and compared with the cached parse.

**How does a new report get in now?**
`apc fetch` downloads pending manifest rows politely and keeps a file only if it came from the company's official host and its first pages name the company and the year end. Then it records the SHA-256 in the manifest. A refused download is marked blocked for a human to supply with `apc add-file`.

