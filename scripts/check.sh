#!/usr/bin/env bash
# Everything CI runs, locally: lint, format check, unit tests, secret scan.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
uv run ruff check .
uv run ruff format --check .
uv run pytest -q -m "not integration"
scripts/secret_scan.sh
