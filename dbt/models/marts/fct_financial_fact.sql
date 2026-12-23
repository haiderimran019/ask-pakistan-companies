-- Grain: company x fiscal year x metric x basis. Only the unconsolidated basis is modelled
-- (ADR-0003); the accepted_values test on basis enforces that no other basis leaks in.
with lines as (
    select l.*
    from {{ ref('fct_fact_line') }} l
    join {{ ref('stg_metrics') }} m using (metric_code)
    where not m.is_internal and l.basis = 'unconsolidated'
),

metric_facts as (
    select
        company_id, fiscal_year, period_end, metric_code, basis,
        sum(value_pkr) as value_pkr,
        bool_and(is_answerable) as is_answerable,
        count(*) as line_count,
        min(document_id::text)::uuid as document_id,
        jsonb_agg(jsonb_build_object(
            'candidate_id', candidate_id, 'document_id', document_id, 'page_no', page_no,
            'bbox', jsonb_build_array(bbox_x0, bbox_top, bbox_x1, bbox_bottom),
            'raw_text', raw_text, 'raw_label', raw_label, 'unit_scale', unit_scale,
            'method', extraction_method, 'status', status, 'component', metric_code
        ) order by page_no, line_no) as citations,
        string_agg(distinct extraction_method, ',') as extraction_methods,
        min(confidence) as confidence
    from lines
    group by company_id, fiscal_year, period_end, metric_code, basis
),

-- Total debt (ADR-0004): only when all four components exist for that year. Built from the
-- printed lines so its citations are the flat list of every component row.
debt as (
    select
        company_id, fiscal_year, period_end, 'total_debt' as metric_code, basis,
        sum(value_pkr) as value_pkr,
        bool_and(is_answerable) as is_answerable,
        count(*) as line_count,
        min(document_id::text)::uuid as document_id,
        jsonb_agg(jsonb_build_object(
            'candidate_id', candidate_id, 'document_id', document_id, 'page_no', page_no,
            'bbox', jsonb_build_array(bbox_x0, bbox_top, bbox_x1, bbox_bottom),
            'raw_text', raw_text, 'raw_label', raw_label, 'unit_scale', unit_scale,
            'method', extraction_method, 'status', status, 'component', metric_code
        ) order by metric_code, page_no, line_no) as citations,
        string_agg(distinct extraction_method, ',') as extraction_methods,
        min(confidence) as confidence
    from lines
    where metric_code like 'debt.%'
    group by company_id, fiscal_year, period_end, basis
    having count(distinct metric_code) = 4
),

all_facts as (
    select * from metric_facts
    union all
    select * from debt
),

-- The same year's figure as printed in the next year's report (its comparative column),
-- built the same way as the facts: one row per metric, and total debt only when all four
-- components are printed. A comparative only counts as a restatement once every line behind
-- it is validated; until then the difference is flagged as pending, with no value shown.
prior_lines as (
    select c.*
    from {{ ref('stg_fact_candidates') }} c
    join {{ ref('stg_metrics') }} m using (metric_code)
    where not m.is_internal and c.basis = 'unconsolidated'
      and c.column_role = 'prior' and c.report_year = c.fiscal_year + 1
      and c.status in ('validated', 'needs_review')
),

comparatives as (
    select
        company_id, fiscal_year, metric_code, basis,
        sum(normalized_value) as value_pkr,
        bool_and(status = 'validated') as all_validated,
        bool_or(restated_flag) as labelled_restated,
        min(document_id::text)::uuid as document_id,
        min(page_no) as page_no,
        jsonb_agg(jsonb_build_object(
            'candidate_id', candidate_id, 'document_id', document_id, 'page_no', page_no,
            'bbox', jsonb_build_array(bbox_x0, bbox_top, bbox_x1, bbox_bottom),
            'raw_text', raw_text, 'raw_label', raw_label, 'unit_scale', unit_scale,
            'method', extraction_method, 'status', status, 'component', metric_code
        ) order by page_no, line_no) as citations
    from prior_lines
    group by company_id, fiscal_year, metric_code, basis

    union all

    select
        company_id, fiscal_year, 'total_debt' as metric_code, basis,
        sum(normalized_value) as value_pkr,
        bool_and(status = 'validated') as all_validated,
        bool_or(restated_flag) as labelled_restated,
        min(document_id::text)::uuid as document_id,
        min(page_no) as page_no,
        jsonb_agg(jsonb_build_object(
            'candidate_id', candidate_id, 'document_id', document_id, 'page_no', page_no,
            'bbox', jsonb_build_array(bbox_x0, bbox_top, bbox_x1, bbox_bottom),
            'raw_text', raw_text, 'raw_label', raw_label, 'unit_scale', unit_scale,
            'method', extraction_method, 'status', status, 'component', metric_code
        ) order by metric_code, page_no, line_no) as citations
    from prior_lines
    where metric_code like 'debt.%'
    group by company_id, fiscal_year, basis
    having count(distinct metric_code) = 4
),

joined as (
    select
        f.*,
        cmp.value_pkr as cmp_value_pkr, cmp.all_validated as cmp_validated,
        cmp.labelled_restated, cmp.document_id as cmp_document_id, cmp.page_no as cmp_page_no,
        cmp.citations as cmp_citations,
        coalesce(cmp.value_pkr <> f.value_pkr, false) as differs
    from all_facts f
    left join comparatives cmp
        on cmp.company_id = f.company_id and cmp.fiscal_year = f.fiscal_year
       and cmp.metric_code = f.metric_code and cmp.basis = f.basis
)

select
    company_id, fiscal_year, period_end, metric_code, basis,
    value_pkr, 'PKR' as currency, is_answerable, line_count, document_id,
    citations, extraction_methods, confidence,
    differs and cmp_validated as restated_flag,
    differs and not cmp_validated as restatement_pending,
    case when differs and cmp_validated then cmp_value_pkr end as restated_value_pkr,
    case when differs and cmp_validated then labelled_restated end as restatement_labelled,
    case when differs and cmp_validated then cmp_document_id end as restated_document_id,
    case when differs and cmp_validated then cmp_page_no end as restated_page_no,
    case when differs and cmp_validated then cmp_citations end as restated_citations
from joined
