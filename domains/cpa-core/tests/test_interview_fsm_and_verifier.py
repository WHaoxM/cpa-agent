"""Tests for AdaptiveInterviewFSM and Anti-Fabrication Resume Critic in domains/cpa-core."""

from __future__ import annotations

from cpa_core.mobile_mcp.interview_fsm import AdaptiveInterviewFSM, InterviewSessionState
from cpa_core.mobile_mcp.resume_verifier import verify_resume_rewrite_no_fabrication


def test_adaptive_interview_fsm_pressure_cap_and_stall_scaffold() -> None:
    fsm = AdaptiveInterviewFSM(max_followup_depth=2, max_questions=6)
    s = InterviewSessionState(topic="backend_redis", difficulty_level=2)

    # 1. Rote memorization triggers up to 2 pressure follow-ups, then logs weakness
    t1 = fsm.step(s, quality="rote_memorization", concept_tag="redis_persistence")
    assert t1.next_state == "S2_PRESSURE_FOLLOWUP"
    t2 = fsm.step(s, quality="logical_gap", concept_tag="redis_persistence")
    assert t2.next_state == "S2_PRESSURE_FOLLOWUP"
    t3 = fsm.step(s, quality="logical_gap", concept_tag="redis_persistence")
    assert t3.next_state == "S1_DIAGNOSE"
    assert "redis_persistence:logical_gap" in s.weaknesses

    # 2. Two consecutive stalls lower difficulty and trigger confidence-preserving scaffold hint
    fsm.step(s, quality="stalled", concept_tag="mysql_mvcc")
    t5 = fsm.step(s, quality="stalled", concept_tag="mysql_mvcc")
    assert t5.next_state == "S2_SCAFFOLD_HINT"
    assert s.difficulty_level == 1

    # 3. Final question settles session
    t6 = fsm.step(s, quality="solid_experience", concept_tag="fastapi_async")
    assert t6.settled is True and t6.next_state == "S3_SETTLE"


def test_anti_fabrication_critic_blocks_invented_skills_and_metrics() -> None:
    orig = "使用 Python 和 FastAPI 开发校园二手交易后端，MySQL 查询耗时降低 30%。"
    ok = verify_resume_rewrite_no_fabrication(
        orig,
        ["基于 Python/FastAPI 构建校园交易平台后端，通过索引优化将 MySQL 查询耗时降低 30%。"],
    )
    assert ok.passed is True

    bad = verify_resume_rewrite_no_fabrication(
        orig,
        ["基于 FastAPI 与 Kafka、Kubernetes 支撑 10万 QPS 高并发流量，性能提升 5倍。"],
    )
    assert bad.passed is False
    assert "kafka" in bad.fabricated_skills and "kubernetes" in bad.fabricated_skills
    assert "5倍" in bad.fabricated_metrics
