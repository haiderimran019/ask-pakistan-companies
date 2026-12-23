select metric_code, name, parent_code, statement_type, definition, sign_rule,
       metric_code like 'check.%' as is_internal
from {{ source('ops', 'metric') }}
