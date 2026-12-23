# ADR-0003: Unconsolidated basis and canonical fact value

**Status:** Accepted (2026-12-23)

## Context
Annual reports contain both consolidated (group) and unconsolidated (standalone) statements. For some companies the two differ hugely: Lucky Cement's consolidated figures include ICI Pakistan and Lucky Motor. Mixing bases in one comparison would be wrong. Each report also restates the prior year as a comparative, sometimes with different numbers.

## Decision
1. **All 150 facts use the unconsolidated basis.** Every company publishes standalone statements, and they describe the cement business itself. Consolidated statements are detected and tagged so they're never mistaken for standalone, but they aren't modeled as facts.
2. Every fact row stores its `basis`, and every SQL template filters on a single basis. A dbt test fails if a comparison view contains more than one basis.
3. **Canonical value = the figure in that fiscal year's own annual report** (current-year column). If a later report restates it, the fact is flagged `restated_flag = true`, and both values are kept with their own citations. Answers disclose the restatement.

## Consequences
- Answers describe the listed cement company, not its group. The UI and answers label figures as "unconsolidated".
- Gold labels for evaluation follow the same rule (value as reported in the year's own report), so accuracy is measured consistently.
