"""Tests for L3 Task-DAG parallel streaming orchestrator, Tool Router, Context Knapsack, and Comfort Gate."""

from __future__ import annotations

import asyncio
import time

import pytest

from runtime.extensions.comfort_gate import (
    IncomingNoveltyEvent,
    apply_anxiety_circuit_breaker,
    build_four_part_comfort_card,
    classify_personal_impact,
    select_mmr_diverse_top_k,
)
from runtime.orchestrator import (
    ContextCandidate,
    TaskDAG,
    TaskDAGExecutor,
    TaskNode,
    ToolRouteCandidate,
    pack_context_knapsack,
    route_tool_subgraph,
)


@pytest.mark.asyncio
async def test_task_dag_parallel_fanout_conditional_edge_and_progressive_card_streaming() -> None:
    dag = TaskDAG()

    async def fast_market(_state: dict) -> dict:
        await asyncio.sleep(0.03)
        return {"trend": 0.27, "card": {"card_type": "market_brief", "title": "成都后端 30d 趋势"}}

    async def slow_funnel(_state: dict) -> dict:
        await asyncio.sleep(0.12)
        return {"diagnosis": "hard_gate_adverse"}

    async def pivot_branch(_state: dict) -> dict:
        return {"branch": "pareto_pivot"}

    async def polish_branch(_state: dict) -> dict:
        return {"branch": "resume_polish"}

    dag.add_node(TaskNode("market", "fanout_read", fast_market, emits_card=True))
    dag.add_node(TaskNode("funnel", "fanout_read", slow_funnel))
    dag.add_node(TaskNode("pivot", "compute_tool", pivot_branch))
    dag.add_node(TaskNode("polish", "compute_tool", polish_branch))

    dag.add_edge("funnel", "pivot", condition=lambda s: s["results"]["funnel"]["diagnosis"] == "hard_gate_adverse")
    dag.add_edge("funnel", "polish", condition=lambda s: s["results"]["funnel"]["diagnosis"] == "resume_recoverable")

    executor = TaskDAGExecutor()
    t0 = time.perf_counter()
    events = []
    async for ev in executor.execute_stream(dag):
        events.append(ev)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Parallel superstep: faster than sequential (150ms) and market card streams before slow funnel completes
    assert elapsed_ms < 220.0
    event_order = [(e.event_type, e.node_id) for e in events]
    assert event_order.index(("dag.ui.card", "market")) < event_order.index(("dag.node.completed", "funnel"))
    assert ("dag.node.completed", "pivot") in event_order
    assert ("dag.node.skipped", "polish") in event_order


def test_tool_router_and_context_knapsack_explicit_truncation() -> None:
    tools = [
        ToolRouteCandidate("cpa_diagnose_resume", "简历与JD差距诊断", tags=("resume", "jd")),
        ToolRouteCandidate("intel_market_brief", "城市岗位薪资与趋势简报", tags=("market",)),
        ToolRouteCandidate("campus_suse_jobs", "四川轻化工大学校招双选会", tags=("campus",)),
        ToolRouteCandidate("emit_card", "输出证据卡", tags=("ui",), always_include=True),
    ]
    routed = route_tool_subgraph("帮我改简历对照JD", tools, required_tags=("resume",), max_tools=2)
    names = [t.name for t in routed]
    assert "emit_card" in names and "cpa_diagnose_resume" in names
    assert len(routed) == 2

    packed = pack_context_knapsack(
        [
            ContextCandidate("m1", "memory", "pinned profile", token_cost=100, relevance=0.5, pinned=True),
            ContextCandidate("t1", "tool_output", "fresh market brief", token_cost=120, relevance=0.95, age_days=1),
            ContextCandidate("h1", "history", "old chat", token_cost=200, relevance=0.2, age_days=30),
        ],
        token_budget=250,
    )
    assert [c.item_id for c in packed.selected] == ["m1", "t1"]
    assert packed.truncated is True
    assert packed.truncated_refs[0]["item_id"] == "h1"
    assert "read_item:history:h1" == packed.truncated_refs[0]["continuation_hint"]


def test_comfort_gate_reassure_and_anxiety_circuit_breaker_and_mmr() -> None:
    hype_event = IncomingNoveltyEvent(
        signal_id="nov_001",
        topic_tag="rust_kernel_hype",
        novelty_score=3.2,
        sentiment="caution",
        related_skills=("rust", "ebpf"),
        related_roles=("systems_kernel",),
        fact_with_sample="近 30 天社区对 Rust 内核讨论度上升 40%（样本 32 条）。",
        nuance_and_limits="主要集中在资深系统岗，校招后端岗位渗透率仍低于 5%。",
        sample_count=32,
    )
    impact = classify_personal_impact(
        hype_event,
        user_skills={"python", "fastapi", "sql"},
        target_roles={"backend"},
    )
    assert impact == "reassure_and_watch"
    card = build_four_part_comfort_card(
        hype_event,
        impact,
        personal_anchor="你的目标是秋招 Python 后端，该方向并非必选项。",
    )
    assert "降噪观察" in card["title"]
    assert "无需打断" in card["data"]["next_action"]

    # Anxiety circuit breaker caps caution cards to 1 when user recently hit adverse events
    paced = apply_anxiety_circuit_breaker(
        [
            {"id": "1", "sentiment": "caution"},
            {"id": "2", "sentiment": "caution"},
            {"id": "3", "sentiment": "positive"},
        ],
        recent_adverse_count=2,
    )
    assert [p["id"] for p in paced] == ["1", "3"]

    # MMR avoids selecting 2 identical topics when an orthogonal topic is available
    diverse = select_mmr_diverse_top_k(
        [
            (0.95, {"id": "a1", "topic_tag": "market"}),
            (0.92, {"id": "a2", "topic_tag": "market"}),
            (0.85, {"id": "b1", "topic_tag": "campus_suse"}),
        ],
        k=2,
        mmr_lambda=0.65,
    )
    assert {d["topic_tag"] for d in diverse} == {"market", "campus_suse"}
