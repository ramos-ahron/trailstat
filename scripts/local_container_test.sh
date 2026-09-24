#!/usr/bin/env bash
# Build the Lambda container image and invoke it through the Lambda Runtime Interface Emulator
# (RIE, bundled in the AWS base image). S3 + DynamoDB are provided by a local moto server, so no
# AWS account or credentials are involved.
#
# Requirements: Docker, and the dev dependencies (pip install -r requirements-dev.txt).
# Usage:  ./scripts/local_container_test.sh
set -euo pipefail
cd "$(dirname "$0")/.."

IMAGE="trailstat:local"
CONTAINER="trailstat-rie"
MOTO_PORT="${MOTO_PORT:-5555}"
RIE_PORT="${RIE_PORT:-9000}"
export PYTHONPATH="src:."

command -v docker >/dev/null || { echo "docker not found - install Docker first" >&2; exit 2; }

TMP="$(mktemp -d)"
cleanup() {
  docker rm -f "$CONTAINER" >/dev/null 2>&1 || true
  [[ -n "${MOTO_PID:-}" ]] && kill "$MOTO_PID" >/dev/null 2>&1 || true
  rm -rf "$TMP"
}
trap cleanup EXIT

echo ">> building image"
docker build --platform linux/amd64 -t "$IMAGE" .

echo ">> starting local moto server on :$MOTO_PORT"
python -m moto.server -H 0.0.0.0 -p "$MOTO_PORT" >"$TMP/moto.log" 2>&1 &
MOTO_PID=$!
for _ in $(seq 1 30); do
  curl -s "http://127.0.0.1:$MOTO_PORT/moto-api/" >/dev/null && break
  sleep 0.5
done

echo ">> creating bucket + table in moto"
AWS_ENDPOINT_URL="http://127.0.0.1:$MOTO_PORT" AWS_ACCESS_KEY_ID=testing \
AWS_SECRET_ACCESS_KEY=testing AWS_DEFAULT_REGION=us-east-1 \
python -c "from tests.support import create_resources; create_resources('local-bucket','local-activities')"

# boto3 would use virtual-hosted-style S3 URLs (bucket.host) for a custom hostname; force path style.
cat >"$TMP/awsconfig" <<'CFG'
[default]
s3 =
    addressing_style = path
CFG

echo ">> starting container (RIE) on :$RIE_PORT"
docker run -d --name "$CONTAINER" --platform linux/amd64 \
  -p "$RIE_PORT:8080" \
  --add-host=host.docker.internal:host-gateway \
  -v "$TMP/awsconfig:/tmp/awsconfig:ro" \
  -e AWS_CONFIG_FILE=/tmp/awsconfig \
  -e AWS_ENDPOINT_URL="http://host.docker.internal:$MOTO_PORT" \
  -e AWS_ACCESS_KEY_ID=testing -e AWS_SECRET_ACCESS_KEY=testing -e AWS_DEFAULT_REGION=us-east-1 \
  -e BUCKET_NAME=local-bucket -e TABLE_NAME=local-activities \
  "$IMAGE" >/dev/null

echo ">> invoking through the Runtime Interface Emulator"
if ! python -m scripts.rie_check --url "http://localhost:$RIE_PORT/2015-03-31/functions/function/invocations"; then
  echo "---- container logs ----" >&2
  docker logs "$CONTAINER" 2>&1 | tail -40 >&2
  exit 1
fi
