#!/usr/bin/env bash
# Scan every tracked file for secrets against the reviewed baseline. Run before each push.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git ls-files -z -- ':!uv.lock' ':!**/pnpm-lock.yaml' \
  | xargs -0 uv run detect-secrets-hook --baseline .secrets.baseline
echo "secret scan: clean"
