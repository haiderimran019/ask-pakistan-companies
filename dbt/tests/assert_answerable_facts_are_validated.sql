-- An answerable fact must not rest on any line that is quarantined or awaiting review.
select f.company_id, f.fiscal_year, f.metric_code
from {{ ref('fct_financial_fact') }} f,
     jsonb_array_elements(f.citations) c
where f.is_answerable and c->>'status' <> 'validated'
