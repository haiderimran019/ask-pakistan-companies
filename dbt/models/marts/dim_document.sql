select d.document_id, d.company_id, c.ticker, d.fiscal_year, d.period_end, d.doc_type,
       d.source_url, d.final_url, d.acquired_via, d.sha256, d.page_count, d.object_key,
       d.downloaded_at,
       d.status
from {{ ref('stg_documents') }} d
join {{ ref('stg_companies') }} c using (company_id)
