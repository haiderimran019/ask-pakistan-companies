-- Current versions only: a superseded document never feeds facts.
select
    document_id, company_id, fiscal_year, period_end, doc_type, source_url, final_url,
    acquired_via, sha256, byte_size, page_count, object_key, downloaded_at, status
from {{ source('ops', 'source_document') }}
where status <> 'superseded'
