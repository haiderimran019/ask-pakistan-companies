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

-- The same year's figure as printed in the next year's report (its comparative column).
comparatives as (
    select
        c.company_id, c.fiscal_year, c.metric_code, c.basis,
        sum(c.normalized_value) as value_pkr,
        bool_or(c.restated_flag) as labelled_restated,
        min(c.document_id::text)::uuid as document_id,
        min(c.page_no) as page_no,
        jsonb_agg(jsonb_build_object(
            'candidate_id', c.candidate_id, 'document_id', c.document_id, 'page_no', c.page_no,
            'bbox', jsonb_build_array(c.bbox_x0, c.bbox_top, c.bbox_x1, c.bbox_bottom),
            'raw_text', c.raw_text, 'raw_label', c.raw_label, 'unit_scale', c.unit_scale,
            'method', c.extraction_method, 'status', c.status, 'component', c.metric_code
        ) order by c.page_no, c.line_no) as citations
    from {{ ref('stg_fact_candidates') }} c
    where c.column_role = 'prior' and c.report_year = c.fiscal_year + 1
      and c.status in ('validated', 'needs_review')
    group by c.company_id, c.fiscal_year, c.metric_code, c.basis
)

select
    f.company_id, f.fiscal_year, f.period_end, f.metric_code, f.basis,
    f.value_pkr, 'PKR' as currency, f.is_answerable, f.line_count, f.document_id,
    f.citations, f.extraction_methods, f.confidence,
    coalesce(cmp.value_pkr <> f.value_pkr, false) as restated_flag,
    case when cmp.value_pkr <> f.value_pkr then cmp.value_pkr end as restated_value_pkr,
    case when cmp.value_pkr <> f.value_pkr then cmp.labelled_restated end
        as restatement_labelled,
    case when cmp.value_pkr <> f.value_pkr then cmp.document_id end as restated_document_id,
    case when cmp.value_pkr <> f.value_pkr then cmp.page_no end as restated_page_no,
    case when cmp.value_pkr <> f.value_pkr then cmp.citations end as restated_citations
from all_facts f
left join comparatives cmp
    on cmp.company_id = f.company_id and cmp.fiscal_year = f.fiscal_year
   and cmp.metric_code = f.metric_code and cmp.basis = f.basis
