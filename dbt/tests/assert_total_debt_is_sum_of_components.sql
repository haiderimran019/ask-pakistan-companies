with comp as (
    select company_id, fiscal_year, basis, sum(value_pkr) as s, count(*) as n
    from {{ ref('fct_financial_fact') }}
    where metric_code like 'debt.%'
    group by 1, 2, 3
)
select t.company_id, t.fiscal_year
from {{ ref('fct_financial_fact') }} t
join comp c using (company_id, fiscal_year, basis)
where t.metric_code = 'total_debt' and (c.n <> 4 or c.s <> t.value_pkr)
