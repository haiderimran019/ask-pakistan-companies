-- One row per company, fiscal year, metric and basis.
select company_id, fiscal_year, metric_code, basis, count(*)
from {{ ref('fct_financial_fact') }}
group by 1, 2, 3, 4
having count(*) > 1
