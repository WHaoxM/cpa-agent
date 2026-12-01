#!/usr/bin/env bash
# Unified monorepo gate: runs all domain test suites, AST boundary guards, and 3-domain evals.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "=== [1/4] domains/agent-cloud (5-layer AST guard + OS + mobile PA extensions) ==="
domains/agent-cloud/.venv/bin/pytest -q domains/agent-cloud/tests

echo "=== [2/4] domains/intel-pipeline (5-layer AST guard + Bronze->Gold + 5-tool MCP) ==="
domains/intel-pipeline/.venv/bin/pytest -q domains/intel-pipeline/tests

echo "=== [3/4] domains/cpa-core (P0-P2 6-tool owner-bound private MCP + 6 Skills) ==="
domains/agent-cloud/.venv/bin/pytest -q domains/cpa-core/tests/test_mobile_mcp_p0.py

echo "=== [4/4] evals (Suite A OS regression + Suite B 3-domain Career HealthBench rubrics) ==="
evals/.venv/bin/pytest -q evals/tests

echo "=== ALL MONOREPO SUITES PASSED ==="
