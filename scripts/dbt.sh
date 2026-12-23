#!/usr/bin/env bash
# Run dbt against the local stack with credentials from .env (never from profiles.yml).
# Usage: scripts/dbt.sh build | scripts/dbt.sh test | scripts/dbt.sh docs generate
set -euo pipefail
cd "$(dirname "$0")/.."
env_file=()
[[ -f .env ]] && env_file=(--env-file .env)
exec uv run "${env_file[@]}" --group dbt dbt "$@" --project-dir dbt --profiles-dir dbt
