#!/usr/bin/env bash
# Local launcher for the Mobile Career PA product profile (3-domain declarative assembly).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export AGENT_CLOUD_PROFILE_PATH="${AGENT_CLOUD_PROFILE_PATH:-$REPO_ROOT/deploy/profiles/mobile-career-pa.yaml}"
export AGENT_CLOUD_ALLOW_DEV_ACTOR="${AGENT_CLOUD_ALLOW_DEV_ACTOR:-true}"
export CPA_OWNER_KEY="${CPA_OWNER_KEY:-default:mobile-demo-user}"

echo "Starting agent-cloud with profile: $AGENT_CLOUD_PROFILE_PATH"
echo "Listening on http://127.0.0.1:${AGENT_CLOUD_PORT:-8000}"

exec "$REPO_ROOT/domains/agent-cloud/.venv/bin/uvicorn" \
  --app-dir "$REPO_ROOT/domains/agent-cloud" \
  edge.http_api:create_app_from_env \
  --factory \
  --host 127.0.0.1 \
  --port "${AGENT_CLOUD_PORT:-8000}"
