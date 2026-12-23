{% docs __overview__ %}
# Ask Pakistan's Companies: data model

Financial facts for 10 PSX-listed cement companies, FY2024 to FY2026, extracted from their
annual-report PDFs. Every value traces back to a page and a bounding box in a source file.

Flow: `ops.*` (written by the Python pipeline) → `staging.stg_*` views → `analytics` marts.
The question-answering API reads only `analytics.mart_qa_facts`, through a read-only role,
and only rows where `is_answerable` is true.
{% enddocs %}

{% docs canonical_value %}
The value for a fiscal year is the figure printed in the current-year column of **that
year's own annual report** (ADR-0003). If the next year's report prints a different
comparative for the same line, the later figure is kept as `restated_value_pkr` and
`restated_flag` is set; the original stays the canonical value so every number matches
the page it cites.
{% enddocs %}

{% docs basis %}
`unconsolidated` (the company's standalone statements) is the only basis modelled. Group
(consolidated) figures for companies such as Lucky Cement include unrelated subsidiaries
and would not compare like for like. Consolidated statements are detected and tagged in
`ops.statement_section` but never become facts; an `accepted_values` test fails the build
if any other basis reaches `fct_financial_fact`.
{% enddocs %}

{% docs total_debt %}
**Total debt** (ADR-0004) = long-term financing (non-current portion, including TFCs,
sukuk and sponsor loans) + current portion of long-term financing + short-term borrowings
(running finance, export refinance, commercial paper) + lease liabilities (IFRS 16,
current and non-current).

Excluded: trade and other payables, accrued mark-up, deferred taxation, deferred
government grant, employee benefits and GIDC.

Each component is stored as its own fact (`debt.*` metrics), so the definition can change
without re-extracting. `total_debt` exists only when all four components exist for the
year. A component whose line is absent from the balance sheet is stored as zero with
method `absent_line` and stays `needs_review` until a person confirms it.
{% enddocs %}

{% docs is_answerable %}
True only when every printed cell behind the value has status `validated`: it passed all
blocking checks (unit magnitude, sign, duplicates, balance identity, year-over-year
limits) and, if any check or extraction flag raised a warning, a reviewer approved it.
Anything else is not used to answer questions.
{% enddocs %}

{% docs citations %}
JSON array with one object per printed cell behind the value: `document_id`, `page_no`
(1-based), `bbox` as `[x0, top, x1, bottom]` in PDF points from the top-left corner,
`raw_text` exactly as printed, `raw_label`, `unit_scale`, extraction `method`, `status`
and the `component` metric. Lines with method `absent_line` have a null bbox.
{% enddocs %}
