select metric_code, name, parent_code, statement_type, definition, sign_rule, is_internal
from {{ ref('stg_metrics') }}
