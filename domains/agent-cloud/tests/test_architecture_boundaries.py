"""Static AST architecture guard enforcing zero legacy coupling and clean 5-layer DAG inside agent-cloud.

Enforced linear microkernel hierarchy:
    contracts (L0) -> services (L1) -> kernel (L2) -> runtime (L3) -> edge (L4)

Specifically prevents:
- Any legacy coupling (`app`, `backend`, `cpa_core`)
- Top-level `apps/` or `plugins/` directories leaking external consumer concerns into the domain
- `kernel/` importing `runtime/` or concrete built-in extensions
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAYERS = ("contracts", "services", "kernel", "runtime", "edge")
FORBIDDEN_TOP_DIRS = ("apps", "plugins")
FORBIDDEN_TOP_IMPORTS = {"app", "backend", "cpa_core", "apps", "plugins"}

ALLOWED_INTERNAL_DEPS: dict[str, set[str]] = {
    "contracts": {"contracts"},
    "services": {"contracts", "services"},
    "kernel": {"contracts", "services", "kernel"},
    "runtime": {"contracts", "services", "kernel", "runtime"},
    "edge": {"contracts", "services", "kernel", "runtime", "edge"},
}


def _imported_top_modules(py_file: Path) -> set[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module.split(".")[0])
    return found


def test_agent_cloud_zero_legacy_coupling_and_strict_5_layer_dag() -> None:
    violations: list[str] = []

    for forbidden_dir in FORBIDDEN_TOP_DIRS:
        if (ROOT / forbidden_dir).exists():
            violations.append(f"Forbidden top-level directory exists: {forbidden_dir}/")

    for layer in LAYERS:
        layer_dir = ROOT / layer
        assert layer_dir.exists(), f"Missing expected layer directory: {layer_dir}"
        for py_file in sorted(layer_dir.rglob("*.py")):
            imports = _imported_top_modules(py_file)
            rel = py_file.relative_to(ROOT).as_posix()

            forbidden_hits = imports & FORBIDDEN_TOP_IMPORTS
            if forbidden_hits:
                violations.append(f"{rel}: forbidden import(s) {sorted(forbidden_hits)}")

            internal_hits = imports & set(LAYERS)
            disallowed = internal_hits - ALLOWED_INTERNAL_DEPS[layer]
            if disallowed:
                violations.append(
                    f"{rel}: layer '{layer}' may not import {sorted(disallowed)} "
                    f"(allowed: {sorted(ALLOWED_INTERNAL_DEPS[layer])})"
                )

    assert not violations, "Architecture boundary violations:\n" + "\n".join(violations)
