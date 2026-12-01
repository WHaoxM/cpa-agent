"""L3 pluggable Task-DAG parallel streaming orchestrator, tool subgraph router, and context knapsack."""

from .context_knapsack import ContextCandidate, ContextPackResult, pack_context_knapsack
from .dag_executor import TaskDAGExecutor
from .task_dag import DAGStreamEvent, NodeExecutionResult, TaskDAG, TaskEdge, TaskNode
from .tool_router import ToolRouteCandidate, route_tool_subgraph

__all__ = [
    "TaskNode",
    "TaskEdge",
    "TaskDAG",
    "NodeExecutionResult",
    "DAGStreamEvent",
    "TaskDAGExecutor",
    "ToolRouteCandidate",
    "route_tool_subgraph",
    "ContextCandidate",
    "ContextPackResult",
    "pack_context_knapsack",
]
