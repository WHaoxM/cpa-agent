"""Native UK AISI Inspect AI `@task` definitions for Suite A & Suite B.

Run with:
    inspect eval runners/inspect_tasks.py@cpa_suite_a_os_regression --model mockllm/model
    inspect eval runners/inspect_tasks.py@cpa_suite_b_career_rubric --model mockllm/model
    inspect view
"""

from __future__ import annotations

from pathlib import Path

from inspect_ai import Task, task
from inspect_ai.dataset import MemoryDataset, Sample
from inspect_ai.scorer import Score, Target, accuracy, mean, scorer
from inspect_ai.solver import Generate, TaskState, solver

from runners.agent_bridge import EvalSuiteRunner, load_suite_yaml

DATASETS_DIR = Path(__file__).resolve().parent.parent / "datasets"


def _dataset_from_yaml(path: Path) -> MemoryDataset:
    data = load_suite_yaml(path)
    samples = [
        Sample(
            id=str(c["id"]),
            input=str(c["prompt"]),
            target=str(c.get("title") or c["id"]),
            metadata={"case": c, "suite": data.get("suite")},
        )
        for c in (data.get("cases") or [])
    ]
    return MemoryDataset(samples=samples, name=str(data.get("suite") or path.stem))


@solver
def cpa_agent_harness_solver(*, mount_intel_mcp: bool = False):
    runner = EvalSuiteRunner()

    async def solve(state: TaskState, generate: Generate) -> TaskState:
        case = state.metadata["case"]
        outcome = await runner._run_single_trial(
            case=case,
            trial_index=0,
            mount_intel_mcp=mount_intel_mcp,
        )
        state.output.completion = outcome.final_answer
        state.metadata["trial_outcome"] = outcome.model_dump(mode="json")
        return state

    return solve


@scorer(metrics=[accuracy(), mean()])
def cpa_composite_scorer():
    async def score(state: TaskState, target: Target) -> Score:
        outcome = state.metadata.get("trial_outcome") or {}
        passed = bool(outcome.get("passed"))
        num_score = float(outcome.get("score", 0.0))
        failures = outcome.get("failure_reasons") or []
        explanation = "PASSED" if passed else "; ".join(failures)
        return Score(
            value=num_score if passed else 0.0,
            answer=state.output.completion[:500],
            explanation=explanation,
            metadata={
                "passed": passed,
                "raw_score": num_score,
                "tool_calls": outcome.get("tool_calls") or [],
                "rubric_results": outcome.get("rubric_results") or [],
            },
        )

    return score


@task
def cpa_suite_a_os_regression() -> Task:
    return Task(
        dataset=_dataset_from_yaml(DATASETS_DIR / "suite_a_os_regression.yaml"),
        solver=cpa_agent_harness_solver(mount_intel_mcp=False),
        scorer=cpa_composite_scorer(),
    )


@task
def cpa_suite_b_career_rubric() -> Task:
    return Task(
        dataset=_dataset_from_yaml(DATASETS_DIR / "suite_b_career_rubric.yaml"),
        solver=cpa_agent_harness_solver(mount_intel_mcp=True),
        scorer=cpa_composite_scorer(),
    )
