"""AST architecture boundary guard for domains/intel-pipeline/.

Enforces strict 5-layer linear DAG:
  L0: contracts
  L1: storage, collectors (may only import contracts)
  L2: processors          (may only import contracts, storage)
  L3: pipelines           (may only import contracts, storage, collectors, processors)
  L4: edge                (may import contracts, pipelines, storage)

Forbids any cross-domain source imports (`backend`, `app`, `cpa_core`, `agent_cloud`, `kernel`, `services`).
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ALLOWED_INTERNAL: dict[str, set[str]] = {
    "contracts": {"contracts"},
    "storage": {"contracts", "storage"},
    "collectors": {"contracts", "collectors"},
    "processors": {"contracts", "storage", "processors"},
    "pipelines": {"contracts", "storage", "collectors", "processors", "pipelines"},
    "edge": {"contracts", "storage", "pipelines", "edge"},
}

FORBIDDEN_EXTERNAL = {"backend", "app", "cpa_core", "agent_cloud", "kernel", "services", "runtime"}


def _imported_top_modules(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.append(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module.split(".")[0])
    return found


def test_strict_five_layer_dag_and_zero_cross_domain_imports() -> None:
    violations: list[str] = []
    internal_layers = set(ALLOWED_INTERNAL.keys())

    for layer, allowed in ALLOWED_INTERNAL.items():
        layer_dir = ROOT / layer
        assert layer_dir.is_dir(), f"Missing expected layer directory: {layer_dir}"
        for py_file in sorted(layer_dir.rglob("*.py")):
            rel = py_file.relative_to(ROOT)
            for mod in _imported_top_modules(py_file):
                if mod in FORBIDDEN_EXTERNAL:
                    violations.append(f"{rel} imports forbidden cross-domain module '{mod}'")
                elif mod in internal_layers and mod not in allowed:
                    violations.append(f"{rel} (layer={layer}) illegally imports '{mod}'")

    assert not violations, "Architecture boundary violations:\n" + "\n".join(violations)
