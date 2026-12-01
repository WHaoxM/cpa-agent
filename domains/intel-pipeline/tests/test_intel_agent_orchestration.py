"""Tests for intel-pipeline 4-loop Agent orchestration: VOI Planner, Lightweight LLM Classifier/Triage, Viewpoint Critic."""

from __future__ import annotations

import pytest

from processors.llm_classifier import LightweightLlmClassifier
from processors.viewpoint_clusterer import ViewpointItem, cluster_viewpoints_and_critic_gate
from processors.voi_planner import CollectionArm, plan_voi_collection_order


def test_voi_planner_prioritizes_data_gap_and_circuit_breaks_failing_sources() -> None:
    arms = [
        CollectionArm("tencent", "成都嵌入式AI", gap_urgency=0.95, staleness=0.8, effective_yield=0.7),
        CollectionArm("rss", "general_news", gap_urgency=0.1, staleness=0.4, effective_yield=0.2),
        CollectionArm("broken_src", "blocked", gap_urgency=1.0, consecutive_failures=3),
    ]
    tasks, broken = plan_voi_collection_order(arms, max_tasks=5)
    assert [t.source for t in tasks] == ["tencent", "rss"]
    assert broken == ["broken_src:blocked"]


@pytest.mark.asyncio
async def test_lightweight_llm_classifier_honest_unconfigured_and_triage_routing() -> None:
    # 1. Without API key -> honest llm_not_configured
    unconfigured = LightweightLlmClassifier(api_key="", invoker=None)
    res_unconf = await unconfigured.analyze("# 测试文章\n正文内容", platform="rss")
    assert res_unconf.classified_by == "llm_not_configured"
    assert res_unconf.genre == "unclassified"

    # 2. Noise early exit
    async def _noise_llm(_sys: str, _usr: str) -> dict:
        return {"genre": "noise", "clean_summary": "水贴", "confidence": 0.9, "info_density": 0.1}

    r_noise = await LightweightLlmClassifier(invoker=_noise_llm).analyze("今天天气不错", platform="rss")
    assert r_noise.triage_route == "early_exit"

    # 3. High-value uncertain long-form post -> escalate_deep
    async def _escalate_llm(_sys: str, _usr: str) -> dict:
        return {
            "genre": "career_viewpoint",
            "clean_summary": "2026 校招后端从纯 CRUD 转向 AI Coding 与工程落地",
            "key_viewpoints": ["考察 AI 协作调试", "周末可演示项目权重上升"],
            "effort_hours_hint": 16,
            "sentiment": "neutral",
            "confidence": 0.62,
            "info_density": 0.88,
        }

    r_esc = await LightweightLlmClassifier(invoker=_escalate_llm).analyze("长文转岗复盘...", platform="rss")
    assert r_esc.triage_route == "escalate_deep"
    assert r_esc.effort_hours_hint == 16.0
    assert r_esc.classified_by.startswith("llm:")


def test_viewpoint_clusterer_and_three_gate_critic() -> None:
    # Passing cluster: >=5 samples, >=2 distinct sources, grounded doc_ids, novel topic
    good_items = [
        ViewpointItem(
            doc_id=f"d{i}",
            source_name="v2ex" if i % 2 == 0 else "hackernews",
            topic_tag="ai_coding_interview_shift",
            summary="大厂校招开始允许并考察 AI Coding 工具链协作",
            counter_point="基础数据结构与系统排错仍是核心门槛" if i == 0 else "",
        )
        for i in range(5)
    ]
    # Failing cluster: single source + duplicate of recent push
    bad_items = [
        ViewpointItem(doc_id=f"b{i}", source_name="only_one_blog", topic_tag="old_pushed_topic", summary="重复内容")
        for i in range(5)
    ]
    clusters = cluster_viewpoints_and_critic_gate(
        good_items + bad_items,
        recent_pushed_topics=["old_pushed_topic"],
    )
    by_topic = {c.topic_tag: c for c in clusters}
    assert by_topic["ai_coding_interview_shift"].critic_passed is True
    assert len(by_topic["ai_coding_interview_shift"].counter_viewpoints) == 1

    assert by_topic["old_pushed_topic"].critic_passed is False
    assert any("single_source_bias" in r for r in by_topic["old_pushed_topic"].critic_rejection_reasons)
    assert "duplicate_recent_7d_push" in by_topic["old_pushed_topic"].critic_rejection_reasons
