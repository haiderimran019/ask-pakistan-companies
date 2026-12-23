-- Every printed cell behind a fact: the current-year column of each year's own report.
select
    candidate_id, company_id, fiscal_year, period_end, metric_code, basis,
    normalized_value as value_pkr, raw_label, raw_text, unit_scale, currency,
    document_id, page_no, line_no, bbox_x0, bbox_top, bbox_x1, bbox_bottom,
    extraction_method, confidence, status, is_answerable, notes
from {{ ref('stg_fact_candidates') }}
where column_role = 'current' and report_year = fiscal_year
