# Interview notes

Plain-language explanations of the key decisions, written so I can explain this project in an interview. New notes are added after each milestone.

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
