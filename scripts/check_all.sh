#!/usr/bin/env bash
# Unified monorepo gate: runs all Python + TypeScript domain suites, AST guards, evals, and contract/client checks.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== [1/6] domains/agent-cloud (5-layer AST guard + OS + mobile PA extensions) ==="
domains/agent-cloud/.venv/bin/pytest -q domains/agent-cloud/tests

echo "=== [2/6] domains/intel-pipeline (5-layer AST guard + Bronze->Gold + 5-tool MCP) ==="
domains/intel-pipeline/.venv/bin/pytest -q domains/intel-pipeline/tests

echo "=== [3/6] domains/cpa-core (P0-P2 6-tool owner-bound private MCP + 6 Skills + calibrator + FSM/verifier) ==="
domains/agent-cloud/.venv/bin/pytest -q domains/cpa-core/tests/test_mobile_mcp_p0.py domains/cpa-core/tests/test_personal_calibrator.py domains/cpa-core/tests/test_interview_fsm_and_verifier.py

echo "=== [4/6] evals (Suite A OS regression + Suite B 3-domain Career HealthBench + profile boot) ==="
evals/.venv/bin/pytest -q evals/tests

echo "=== [5/6] TypeScript domains (account-billing + campus-hub) ==="
for ts_domain in domains/account-billing domains/campus-hub; do
  if [ -d "$ts_domain/node_modules" ]; then
    (cd "$ts_domain" && npm run --silent typecheck && npm test --silent)
  else
    echo "$ts_domain/node_modules not installed; skipping (run: cd $ts_domain && npm install)"
  fi
done

echo "=== [6/6] packages/contracts + deploy YAML + clients/mobile-pa ==="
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
  echo "clients/mobile-pa/node_modules not installed; skipping Vite build"
fi

echo "=== ALL MONOREPO SUITES PASSED ==="
