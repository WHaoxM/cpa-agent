"""Data models for L3 Task-DAG Superstep orchestration (LangGraph Pregel-inspired)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Literal

NodeKind = Literal["fanout_read", "compute_tool", "conditional_gate", "synthesize"]

NodeHandler = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
EdgePredicate = Callable[[dict[str, Any]], bool]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TaskNode:
    node_id: str
    kind: NodeKind
    handler: NodeHandler
    tool_tags: tuple[str, ...] = ()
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
    timestamp: str = field(default_factory=utc_now_iso)


class TaskDAG:
    """Directed Acyclic Graph of agent orchestration steps with optional conditional edges."""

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

    def outgoing_edges(self, node_id: str) -> list[TaskEdge]:
        return [e for e in self.edges if e.source == node_id]
