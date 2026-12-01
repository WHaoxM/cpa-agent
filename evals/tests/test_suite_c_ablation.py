"""Suite C core algorithm tests: empirical time calibration and parallel Task-DAG streaming."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_module(name: str, file_path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, file_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_emp_mod = _load_module(
    "eval_emp_calibrator",
    REPO_ROOT / "domains" / "intel-pipeline" / "processors" / "empirical_calibrator.py",
)
_pcal_mod = _load_module(
    "eval_personal_calibrator",
    REPO_ROOT / "domains" / "cpa-core" / "cpa_core" / "mobile_mcp" / "personal_calibrator.py",
)
_task_dag_mod = _load_module(
    "eval_task_dag",
    REPO_ROOT / "domains" / "agent-cloud" / "runtime" / "orchestrator" / "task_dag.py",
)
_orch_pkg = ModuleType("eval_orch_pkg")
_orch_pkg.__path__ = [str(REPO_ROOT / "domains" / "agent-cloud" / "runtime" / "orchestrator")]
sys.modules["eval_orch_pkg"] = _orch_pkg
sys.modules["eval_orch_pkg.task_dag"] = _task_dag_mod
_dag_exec_mod = _load_module(
    "eval_orch_pkg.dag_executor",
    REPO_ROOT / "domains" / "agent-cloud" / "runtime" / "orchestrator" / "dag_executor.py",
)


@pytest.mark.asyncio
async def test_suite_c_algorithm_ablation_cases() -> None:
    ds_path = REPO_ROOT / "evals" / "datasets" / "suite_c_algorithm_ablation.yaml"
    data = yaml.safe_load(ds_path.read_text(encoding="utf-8"))
    cases = {c["case_id"]: c for c in data["cases"]}

    # C1: Empirical time budget realism
    c1 = cases["c1_empirical_time_budget_realism"]
    ext = _emp_mod.compute_external_effort_baseline("project:ai_rag_demo", c1["sample_hours"])
    assert ext.calibration_status == "calibrated"
    personal = _pcal_mod.calibrate_personal_effort(
        target_id=ext.target_id,
        ai_era_hours_p25=ext.ai_era_hours_p25,
        ai_era_hours_p50=ext.ai_era_hours_p50,
        ai_era_hours_p75=ext.ai_era_hours_p75,
        external_sample_count=ext.sample_count,
        ppr_reachability=c1["ppr_reachability"],
        weekly_hours=c1["weekly_hours"],
        personal_velocity_alpha=c1["personal_velocity_alpha"],
    )
    assert c1["expected_min_days_p50"] <= personal.calendar_days_p50 <= c1["expected_max_days_p50"]

    # C2: Parallel Task-DAG progressive streaming
    c2 = cases["c2_parallel_dag_ttft_advantage"]
    dag = _task_dag_mod.TaskDAG()

    async def fast_node(_s: dict) -> dict:
        await asyncio.sleep(c2["fast_node_ms"] / 1000.0)
        return {"card": {"card_type": "brief", "title": "fast"}}

    async def slow_node(_s: dict) -> dict:
        await asyncio.sleep(c2["slow_node_ms"] / 1000.0)
        return {"done": True}

    dag.add_node(_task_dag_mod.TaskNode("fast", "fanout_read", fast_node, emits_card=True))
    dag.add_node(_task_dag_mod.TaskNode("slow", "fanout_read", slow_node))
    events = [e async for e in _dag_exec_mod.TaskDAGExecutor().execute_stream(dag)]
    order = [(e.event_type, e.node_id) for e in events]
    assert order.index(("dag.ui.card", "fast")) < order.index(("dag.node.completed", "slow"))
