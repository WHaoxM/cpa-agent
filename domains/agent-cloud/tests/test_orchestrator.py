"""Tests for general-purpose L3 Task-DAG parallel streaming orchestrator, Tool Router, and Context Knapsack."""

from __future__ import annotations

import asyncio
import time

import pytest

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
    events = [ev async for ev in executor.execute_stream(dag)]
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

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
    assert packed.truncated_refs[0]["continuation_hint"] == "read_item:history:h1"
