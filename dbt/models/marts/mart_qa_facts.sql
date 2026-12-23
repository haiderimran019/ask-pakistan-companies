-- What the question-answering API reads (through a read-only role).
select
    c.ticker, c.legal_name as company, f.fiscal_year, f.period_end, f.metric_code,
    m.name as metric_name, f.basis, f.value_pkr, f.currency, f.is_answerable,
    f.restated_flag, f.restatement_pending, f.restated_value_pkr, f.restated_citations, f.citations, d.source_url, d.sha256,
    f.document_id, f.extraction_methods, f.confidence
from {{ ref('fct_financial_fact') }} f
join {{ ref('dim_company') }} c using (company_id)
left join {{ ref('dim_metric') }} m using (metric_code)
left join {{ ref('dim_document') }} d using (document_id)
