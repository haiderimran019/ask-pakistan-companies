select distinct fiscal_year, period_end
from {{ ref('stg_fact_candidates') }}
