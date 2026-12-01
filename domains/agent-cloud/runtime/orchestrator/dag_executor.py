"""Parallel Superstep Task-DAG executor with progressive SSE card streaming."""

from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator

from .task_dag import DAGStreamEvent, NodeExecutionResult, TaskDAG, TaskNode


class TaskDAGExecutor:
    """Executes a TaskDAG in topological Supersteps with concurrent fan-out and progressive streaming.

    As soon as any node in a parallel superstep completes, `execute_stream` yields its
    `dag.node.completed` (and optional `dag.ui.card`) event immediately without waiting
    for slower sibling nodes.
    """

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
                    # Node runs if at least one incoming edge comes from a completed node whose predicate passes.
                    any_active = False
                    for e in incoming:
                        src_res = completed[e.source]
                        if src_res.status != "completed":
                            continue
                        if e.condition is None or e.condition(state):
                            any_active = True
                            break
                    if not any_active:
                        skipped_nodes.append(dag.nodes[nid])
                        continue
                ready_nodes.append(dag.nodes[nid])

            if not ready_nodes and not skipped_nodes:
                raise RuntimeError(f"Cycle or unresolvable dependency in TaskDAG: {sorted(remaining)}")

            for node in skipped_nodes:
                remaining.remove(node.node_id)
                completed[node.node_id] = NodeExecutionResult(node_id=node.node_id, status="skipped")
                yield DAGStreamEvent(
                    event_type="dag.node.skipped",
                    superstep=superstep,
                    node_id=node.node_id,
                    payload={"reason": "condition_not_met"},
                )

            if not ready_nodes:
                continue

            yield DAGStreamEvent(
                event_type="dag.superstep.started",
                superstep=superstep,
                node_id=",".join(n.node_id for n in ready_nodes),
                payload={"parallel_nodes": [n.node_id for n in ready_nodes]},
            )

            queue: asyncio.Queue[tuple[TaskNode, NodeExecutionResult]] = asyncio.Queue()

            async def _run_one(node: TaskNode) -> None:
                t0 = time.perf_counter()
                try:
                    out = await node.handler(state)
                    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
                    res = NodeExecutionResult(
                        node_id=node.node_id,
                        status="completed",
                        output=dict(out or {}),
                        elapsed_ms=elapsed,
                    )
                except Exception as exc:
                    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
                    res = NodeExecutionResult(
                        node_id=node.node_id,
                        status="failed",
                        elapsed_ms=elapsed,
                        error=str(exc),
                    )
                await queue.put((node, res))

            for node in ready_nodes:
                yield DAGStreamEvent(
                    event_type="dag.node.started",
                    superstep=superstep,
                    node_id=node.node_id,
                    payload={"kind": node.kind},
                )

            tasks = [asyncio.create_task(_run_one(n)) for n in ready_nodes]
            for _ in range(len(ready_nodes)):
                node, res = await queue.get()
                remaining.remove(node.node_id)
                completed[node.node_id] = res
                if res.status == "completed":
                    state["results"][node.node_id] = res.output
                yield DAGStreamEvent(
                    event_type="dag.node.completed",
                    superstep=superstep,
                    node_id=node.node_id,
                    elapsed_ms=res.elapsed_ms,
                    payload={"status": res.status, "output": res.output, "error": res.error},
                )
                if node.emits_card and res.status == "completed" and "card" in res.output:
                    yield DAGStreamEvent(
                        event_type="dag.ui.card",
                        superstep=superstep,
                        node_id=node.node_id,
                        elapsed_ms=res.elapsed_ms,
                        payload={"card": res.output["card"]},
                    )

            await asyncio.gather(*tasks)
            superstep += 1

    async def execute(
        self,
        dag: TaskDAG,
        initial_state: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], list[DAGStreamEvent]]:
        state = dict(initial_state or {})
        state.setdefault("results", {})
        events: list[DAGStreamEvent] = []
        async for ev in self.execute_stream(dag, state):
            events.append(ev)
        return state, events
