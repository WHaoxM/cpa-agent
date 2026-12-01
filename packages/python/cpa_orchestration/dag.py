"""Pure-stdlib async Superstep Task-DAG engine (zero business or domain dependencies)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Awaitable, Callable, Literal

NodeHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
EdgePredicate = Callable[[dict[str, Any]], bool]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TaskNode:
    node_id: str
    kind: str
    handler: NodeHandler
    emits_card: bool = False


@dataclass
class TaskEdge:
    source: str
    target: str
    condition: EdgePredicate | None = None


@dataclass
class NodeExecutionResult:
    node_id: str
    status: Literal["completed", "skipped", "failed"]
    output: dict[str, Any] = field(default_factory=dict)
    elapsed_ms: float = 0.0
    error: str = ""


@dataclass
class DAGStreamEvent:
    event_type: Literal[
        "dag.superstep.started",
        "dag.node.started",
        "dag.node.completed",
        "dag.node.skipped",
        "dag.ui.card",
    ]
    superstep: int
    node_id: str
    elapsed_ms: float = 0.0
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=_utc_now_iso)


class TaskDAG:
    def __init__(self) -> None:
        self.nodes: dict[str, TaskNode] = {}
        self.edges: list[TaskEdge] = []

    def add_node(self, node: TaskNode) -> None:
        if node.node_id in self.nodes:
            raise ValueError(f"Duplicate node_id: {node.node_id}")
        self.nodes[node.node_id] = node

    def add_edge(self, source: str, target: str, *, condition: EdgePredicate | None = None) -> None:
        if source not in self.nodes or target not in self.nodes:
            raise ValueError(f"Edge references unknown node: {source} -> {target}")
        self.edges.append(TaskEdge(source=source, target=target, condition=condition))

    def incoming_edges(self, node_id: str) -> list[TaskEdge]:
        return [e for e in self.edges if e.target == node_id]


class TaskDAGExecutor:
    async def execute_stream(
        self,
        dag: TaskDAG,
        initial_state: dict[str, Any] | None = None,
    ) -> AsyncIterator[DAGStreamEvent]:
        state: dict[str, Any] = dict(initial_state or {})
        state.setdefault("results", {})
        completed: dict[str, NodeExecutionResult] = {}
        remaining = set(dag.nodes.keys())
        superstep = 0

        while remaining:
            ready_nodes: list[TaskNode] = []
            skipped_nodes: list[TaskNode] = []
            for nid in sorted(remaining):
                incoming = dag.incoming_edges(nid)
                if not all(e.source in completed for e in incoming):
                    continue
                if incoming:
                    any_active = any(
                        completed[e.source].status == "completed" and (e.condition is None or e.condition(state))
                        for e in incoming
                    )
                    if not any_active:
                        skipped_nodes.append(dag.nodes[nid])
                        continue
                ready_nodes.append(dag.nodes[nid])

            if not ready_nodes and not skipped_nodes:
                raise RuntimeError(f"Cycle or unresolvable dependency in TaskDAG: {sorted(remaining)}")

            for node in skipped_nodes:
                remaining.remove(node.node_id)
                completed[node.node_id] = NodeExecutionResult(node_id=node.node_id, status="skipped")
                yield DAGStreamEvent("dag.node.skipped", superstep, node.node_id, payload={"reason": "condition_not_met"})

            if not ready_nodes:
                continue

            yield DAGStreamEvent(
                "dag.superstep.started",
                superstep,
                ",".join(n.node_id for n in ready_nodes),
                payload={"parallel_nodes": [n.node_id for n in ready_nodes]},
            )
            queue: asyncio.Queue[tuple[TaskNode, NodeExecutionResult]] = asyncio.Queue()

            async def _run_one(node: TaskNode) -> None:
                t0 = time.perf_counter()
                try:
                    out = await node.handler(state)
                    res = NodeExecutionResult(node.node_id, "completed", dict(out or {}), round((time.perf_counter() - t0) * 1000.0, 2))
                except Exception as exc:
                    res = NodeExecutionResult(node.node_id, "failed", {}, round((time.perf_counter() - t0) * 1000.0, 2), str(exc))
                await queue.put((node, res))

            for node in ready_nodes:
                yield DAGStreamEvent("dag.node.started", superstep, node.node_id, payload={"kind": node.kind})

            tasks = [asyncio.create_task(_run_one(n)) for n in ready_nodes]
            for _ in range(len(ready_nodes)):
                node, res = await queue.get()
                remaining.remove(node.node_id)
                completed[node.node_id] = res
                if res.status == "completed":
                    state["results"][node.node_id] = res.output
                yield DAGStreamEvent(
                    "dag.node.completed",
                    superstep,
                    node.node_id,
                    elapsed_ms=res.elapsed_ms,
                    payload={"status": res.status, "output": res.output, "error": res.error},
                )
                if node.emits_card and res.status == "completed" and "card" in res.output:
                    yield DAGStreamEvent("dag.ui.card", superstep, node.node_id, elapsed_ms=res.elapsed_ms, payload={"card": res.output["card"]})

            await asyncio.gather(*tasks)
            superstep += 1
