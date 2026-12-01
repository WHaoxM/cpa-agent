"""Tests for public graph algorithms (PPR, Prerequisite DAG, Pareto), empirical calibration, and novelty filter."""

from __future__ import annotations

from processors.empirical_calibrator import compute_external_effort_baseline
from processors.graph_algorithms import (
    CandidateRoleMetrics,
    SkillNodeSpec,
    compute_personalized_pagerank,
    compute_role_transition_pareto,
    plan_prerequisite_learning_path,
)
from processors.novelty_detector import MetricObservation, detect_novelty_signals


def test_ppr_ranks_closer_connected_skills_higher_from_user_seed() -> None:
    adj = {
        "skill:python": {"skill:fastapi": 2.0, "skill:rag": 1.0},
        "skill:fastapi": {"skill:python": 1.0, "skill:docker": 1.5, "skill:rag": 1.0},
        "skill:docker": {"skill:k8s": 1.0},
        "skill:k8s": {"skill:docker": 1.0},
        "skill:rust": {"skill:ebpf": 1.0},
    }
    scores = compute_personalized_pagerank(adj, {"skill:python": 1.0})
    assert scores["skill:fastapi"] > scores["skill:k8s"]
    assert scores["skill:rag"] > scores["skill:rust"]


def test_prerequisite_learning_path_respects_topology_and_budget() -> None:
    skills = [
        SkillNodeSpec("linux", role_weight=0.3, est_hours=6.0),
        SkillNodeSpec("docker", role_weight=0.6, est_hours=8.0),
        SkillNodeSpec("k8s", role_weight=0.9, est_hours=20.0),
        SkillNodeSpec("redis", role_weight=0.7, est_hours=6.0),
    ]
    prereqs = [("linux", "docker"), ("docker", "k8s")]
    plan = plan_prerequisite_learning_path(
        skills,
        prereqs,
        owned_skills=set(),
        time_budget_hours=20.0,
    )
    assert "k8s" in plan.skipped_over_budget
    assert plan.total_hours <= 20.0
    if "docker" in plan.ordered_skills:
        assert plan.ordered_skills.index("linux") < plan.ordered_skills.index("docker")


def test_role_transition_pareto_eliminates_dominated_roles() -> None:
    owned = {"python", "sql", "fastapi"}
    candidates = [
        CandidateRoleMetrics("r_ai_backend", "AI 后端", frozenset({"python", "fastapi", "rag", "sql"}), 0.35, 24.0),
        CandidateRoleMetrics("r_dominated", "普通外包后端", frozenset({"python", "fastapi", "java", "k8s"}), 0.05, 14.0),
        CandidateRoleMetrics("r_data_eng", "数据工程", frozenset({"python", "sql", "spark"}), 0.12, 26.0),
    ]
    frontier = compute_role_transition_pareto(owned, candidates)
    ids = [r.role_id for r in frontier]
    assert "r_ai_backend" in ids
    assert "r_data_eng" in ids
    assert "r_dominated" not in ids


def test_empirical_effort_calibrator_enforces_min_sample_honesty() -> None:
    low = compute_external_effort_baseline("skill:ebpf", [10.0, 14.0, 18.0])
    assert low.calibration_status == "insufficient_empirical_data"
    assert low.sample_count == 3

    cal = compute_external_effort_baseline("project:rag_demo", [8.0, 10.0, 12.0, 14.0, 18.0, 22.0])
    assert cal.calibration_status == "calibrated"
    assert cal.ai_era_hours_p25 < cal.ai_era_hours_p50 < cal.ai_era_hours_p75


def test_novelty_detector_filters_noise_and_emits_high_gain_shifts() -> None:
    obs = [
        MetricObservation(
            topic_tag="crud_noise",
            role_id="backend",
            region_name="成都",
            current_share=0.51,
            baseline_share=0.50,
            baseline_std=0.05,
            sample_count=40,
        ),
        MetricObservation(
            topic_tag="ai_coding_workflow",
            role_id="backend",
            region_name="成都",
            current_share=0.28,
            baseline_share=0.10,
            baseline_std=0.04,
            sample_count=48,
            related_skills=("python", "agent"),
            viewpoint_summary="校招面经高频考察 AI 工具链协作",
        ),
    ]
    signals, silent = detect_novelty_signals(obs, user_prior_beliefs=["python 八股文"])
    assert silent == 1
    assert len(signals) == 1
    assert signals[0].topic_tag == "ai_coding_workflow"
    assert signals[0].shift_type == "belief_conflict"
    assert "48 条成都backend样本" in signals[0].fact_with_sample
