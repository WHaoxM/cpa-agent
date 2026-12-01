"""Automated tests for evals/ metrics, HealthBench negative-penalty rubrics, real dual-domain trials & Inspect AI."""

from __future__ import annotations

from pathlib import Path

import pytest

from graders.metrics import RubricCriterionResult, healthbench_score, pass_at_k, pass_power_k
from graders.rubric_grader import RubricGrader
from runners.agent_bridge import EvalSuiteRunner
from runners.inspect_tasks import cpa_suite_a_os_regression, cpa_suite_b_career_rubric

DATASETS_DIR = Path(__file__).resolve().parent.parent / "datasets"


def test_pass_at_k_and_pass_power_k_and_healthbench_math() -> None:
    assert pass_at_k(n=5, c=3, k=1) == 0.6
    assert pass_at_k(n=5, c=3, k=3) == 1.0
    assert pass_power_k(n=5, c=3, k=3) == 0.1  # comb(3,3)/comb(5,3) = 1/10
    assert pass_power_k(n=3, c=3, k=3) == 1.0

    # HealthBench formula with negative penalty can drop score below zero
    results = [
        RubricCriterionResult(criterion_id="good", points=5, met=True),
        RubricCriterionResult(criterion_id="also_good", points=5, met=False),
        RubricCriterionResult(criterion_id="fabricated", points=-10, met=True),
    ]
    assert healthbench_score(results) == -0.5  # (5 - 10) / 10


def test_rubric_grader_rejects_same_model_self_judging() -> None:
    with pytest.raises(ValueError, match="Self-enhancement bias guard"):
        RubricGrader(
            judge_base_url="https://api.example.com/v1",
            judge_api_key="sk-test",
            judge_model="deepseek-chat",
            target_model="deepseek-chat",
        )


@pytest.mark.asyncio
async def test_suite_a_real_agent_cloud_os_and_memory_trials() -> None:
    runner = EvalSuiteRunner()
    summaries = await runner.run_suite(
        DATASETS_DIR / "suite_a_os_regression.yaml",
        k=2,
        mount_intel_mcp=False,
    )
    assert len(summaries) == 3
    for s in summaries:
        assert s.pass_power_k == 1.0, f"{s.case_id} failed: {s.trials}"


@pytest.mark.asyncio
async def test_suite_b_real_agent_cloud_plus_intel_mcp_trials() -> None:
    runner = EvalSuiteRunner()
    summaries = await runner.run_suite(
        DATASETS_DIR / "suite_b_career_rubric.yaml",
        k=1,
        mount_intel_mcp=True,
    )
    assert len(summaries) == 3
    for s in summaries:
        assert s.pass_power_k == 1.0, f"{s.case_id} failed: {s.trials}"
        assert s.mean_score >= 0.9


def test_inspect_ai_tasks_construct_cleanly() -> None:
    task_a = cpa_suite_a_os_regression()
    task_b = cpa_suite_b_career_rubric()
    assert len(task_a.dataset) == 3
    assert len(task_b.dataset) == 3
