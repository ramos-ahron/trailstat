#!/usr/bin/env bash
# Usage: scripts/loadtest/run.sh <api-base-url> [total_requests=500] [users=5] [target_rps=20]
# Example: scripts/loadtest/run.sh https://abc123.execute-api.us-east-1.amazonaws.com/prod 500
# Needs: pip install -r scripts/loadtest/requirements.txt
set -euo pipefail
cd "$(dirname "$0")/../.."

URL="${1:?usage: run.sh <api-base-url> [total=500] [users=5] [rps=20]}"
export LT_TOTAL="${2:-500}"
export LT_USERS="${3:-5}"
export LT_RPS="${4:-20}"
export PYTHONPATH=".${PYTHONPATH:+:$PYTHONPATH}"
export LT_OUT="loadtest-$(date +%Y%m%dT%H%M%S).txt"

echo "Sending ${LT_TOTAL} analysis requests to ${URL} (users=${LT_USERS}, ~${LT_RPS} rps)..."
locust -f scripts/loadtest/locustfile.py --headless --host "${URL%/}" \
  -u "${LT_USERS}" -r "${LT_USERS}" --only-summary --loglevel WARNING
echo "Summary also saved to ${LT_OUT}"
