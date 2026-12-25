# ADR-0003: Unconsolidated basis and canonical fact value

**Status:** Accepted (2026-12-23); point 2 updated by [ADR-0006](0006-static-snapshot-only.md)

## Context
Annual reports contain both consolidated (group) and unconsolidated (standalone) statements. For some companies the two differ hugely: Lucky Cement's consolidated figures include ICI Pakistan and Lucky Motor. Mixing bases in one comparison would be wrong. Each report also restates the prior year as a comparative, sometimes with different numbers.

## Decision
1. **All 150 facts use the unconsolidated basis.** Every company publishes standalone statements, and they describe the cement business itself. Consolidated statements are detected and tagged so they're never mistaken for standalone, but they aren't modeled as facts.
2. The snapshot records one basis (`basis: unconsolidated`) and reads only unconsolidated statements, so no comparison can mix bases.
3. **Canonical value = the figure in that fiscal year's own annual report** (current-year column). If the next year's report prints a different comparative and every line behind it is validated, the fact carries the restated value with its own citations, and the dashboard labels it. If those lines are not all validated, the fact is marked as a pending restatement and keeps only its own value.

## Consequences
- Figures describe the listed cement company, not its group. The dashboard labels them "unconsolidated".
