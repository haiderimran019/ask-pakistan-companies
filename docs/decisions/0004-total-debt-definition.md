# ADR-0004: Definition of total debt

**Status:** Proposed. Awaiting confirmation from the project owner before extraction rules are written (Milestone 2).

## Context
"Total debt" doesn't appear as a single line in most statements of financial position. Companies split borrowings across several lines and name them differently: long-term financing, TFCs, sukuk, running finance, export refinance, lease liabilities. Concessional SBP loans (TERF/LTFF) are split under IAS 20 into a loan carried at fair value plus a deferred government grant. A comparison is only meaningful if every company is measured the same way.

## Decision (proposed)
**Total debt = sum of these interest-bearing borrowings, unconsolidated, at the period end:**

| Component code | Included |
|---|---|
| `debt.long_term_financing` | Long-term financing / loans, non-current portion, including TFCs, sukuk and loans from related parties or sponsors |
| `debt.current_portion_ltf` | Current portion of long-term financing |
| `debt.short_term_borrowings` | Short-term borrowings: running finance, export refinance, finance against imports, commercial paper |
| `debt.lease_liabilities` | Lease liabilities under IFRS 16, non-current + current |

**Excluded:** trade and other payables, accrued mark-up or interest, deferred taxation, the deferred government grant (IAS 20 portion of concessional loans), employee benefit obligations, GIDC and other statutory levies, contract liabilities.

Each component is stored as its own fact (`parent_code = total_debt`), with its own page and bounding box. `total_debt` is computed in dbt as their sum. A validation check compares the sum to any borrowing subtotal the report itself prints.

## Consequences
- The definition can be changed later without re-extracting: only the dbt sum changes.
- Missing components:
  - If the statement shows the line as nil or "–", the component is zero, cited to that cell.
  - If the statement of financial position has no such line at all, the component is recorded as zero with extraction method `absent_line`. It cites the statement page and is flagged for review.
  - If the extractor can't tell whether the line exists, the component is quarantined. It's never silently treated as zero.
