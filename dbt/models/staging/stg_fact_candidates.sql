-- One row per printed cell. Candidates from superseded documents are dropped here.
select
    fc.candidate_id, fc.document_id, fc.company_id, fc.metric_code, fc.fiscal_year,
    d.fiscal_year as report_year, fc.period_end, fc.column_role, fc.basis, fc.statement_type,
    fc.raw_label, fc.raw_text, fc.value_as_printed, fc.unit_scale, fc.normalized_value,
    fc.currency, fc.restated_flag, fc.page_no, fc.line_no,
    fc.bbox_x0, fc.bbox_top, fc.bbox_x1, fc.bbox_bottom,
    fc.extraction_method, fc.extractor_version, fc.confidence, fc.status, fc.notes,
    fc.status = 'validated' as is_answerable
from {{ source('ops', 'fact_candidate') }} fc
join {{ ref('stg_documents') }} d using (document_id)
