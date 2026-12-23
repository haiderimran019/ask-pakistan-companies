-- Assets = equity + liabilities (within 0.5%) for every answerable total-assets fact.
with ta as (
    select company_id, fiscal_year, value_pkr
    from {{ ref('fct_financial_fact') }}
    where metric_code = 'total_assets' and is_answerable
),
el as (
    select company_id, fiscal_year, value_pkr
    from {{ ref('fct_fact_line') }}
    where metric_code = 'check.total_equity_and_liabilities'
)
select ta.company_id, ta.fiscal_year, ta.value_pkr as total_assets, el.value_pkr as eq_liab
from ta join el using (company_id, fiscal_year)
where abs(ta.value_pkr - el.value_pkr) > 0.005 * ta.value_pkr
