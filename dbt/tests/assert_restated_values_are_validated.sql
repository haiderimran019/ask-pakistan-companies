-- A restated value may only be shown when it comes from validated lines, and a fact cannot be
-- both restated and pending.
select company_id, fiscal_year, metric_code
from {{ ref('fct_financial_fact') }}
where (restated_flag and restatement_pending)
   or (restated_value_pkr is not null and not restated_flag)
   or (restatement_pending and restated_value_pkr is not null)
   or exists (
        select 1 from jsonb_array_elements(coalesce(restated_citations, '[]'::jsonb)) e
        where e->>'status' <> 'validated')
