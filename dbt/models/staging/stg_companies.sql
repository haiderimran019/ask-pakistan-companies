select company_id, ticker, legal_name, fy_end_month, website, psx_url
from {{ source('ops', 'company') }}
