select l.candidate_id
from {{ ref('fct_fact_line') }} l
join {{ source('ops', 'source_document') }} d using (document_id)
where d.status = 'superseded'
