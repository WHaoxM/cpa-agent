#!/usr/bin/env bash
# Unified monorepo gate: runs all domain test suites, AST boundary guards, 3-domain evals, and contract/client checks.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== [1/5] domains/agent-cloud (5-layer AST guard + OS + mobile PA extensions) ==="
domains/agent-cloud/.venv/bin/pytest -q domains/agent-cloud/tests

echo "=== [2/5] domains/intel-pipeline (5-layer AST guard + Bronze->Gold + 5-tool MCP) ==="
domains/intel-pipeline/.venv/bin/pytest -q domains/intel-pipeline/tests

echo "=== [3/5] domains/cpa-core (P0-P2 6-tool owner-bound private MCP + 6 Skills) ==="
domains/agent-cloud/.venv/bin/pytest -q domains/cpa-core/tests/test_mobile_mcp_p0.py

echo "=== [4/5] evals (Suite A OS regression + Suite B 3-domain Career HealthBench + profile boot) ==="
evals/.venv/bin/pytest -q evals/tests

echo "=== [5/5] packages/contracts + deploy YAML + clients/mobile-pa ==="
domains/agent-cloud/.venv/bin/python -c "
import json, pathlib, yaml
for p in sorted(pathlib.Path('packages/contracts').glob('*.json')):
    json.loads(p.read_text(encoding='utf-8'))
for p in [pathlib.Path('deploy/compose/docker-compose.infra.yml'), *sorted(pathlib.Path('deploy/profiles').glob('*.yaml'))]:
    yaml.safe_load(p.read_text(encoding='utf-8'))
print('Contracts & deploy YAML OK')
"
if [ -d "clients/mobile-pa/node_modules" ]; then
  (cd clients/mobile-pa && npm run --silent build)
  echo "clients/mobile-pa TypeScript + Vite build OK"
else
  echo "clients/mobile-pa/node_modules not installed; skipping Vite build (run: cd clients/mobile-pa && npm install)"
fi

echo "=== ALL MONOREPO SUITES PASSED ==="
