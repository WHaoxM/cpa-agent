"""MCP-compatible tool contracts, permission policies, approvals, and dual-channel results."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolRiskLevel(str, Enum):
    READ_ONLY = "read_only"
    MUTATING = "mutating"
    EXTERNAL = "external"


class PermissionMode(str, Enum):
    """Claude-Code-style runtime permission modes."""

    READONLY = "readonly"  # Mutating/external tools hidden or denied without prompt
    DEFAULT = "default"  # Read-only allowed; mutating/external pause for human approval
    AUTO = "auto"  # Pre-approved workspace tools allowed automatically (still audited)


class PermissionDecision(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


class ToolSpec(BaseModel):
    """MCP-compatible tool declaration shared across builtin, plugin, app, and external MCP tools."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(min_length=1)
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    risk_level: ToolRiskLevel = ToolRiskLevel.READ_ONLY
    source: Literal["builtin", "plugin", "app", "mcp"] = "builtin"
    server_name: str | None = None
    timeout_seconds: float = Field(default=60.0, gt=0.0, le=600.0)
    parallel_safe: bool | None = None

    @property
    def is_parallel_safe(self) -> bool:
        if self.parallel_safe is not None:
            return self.parallel_safe
        return self.risk_level == ToolRiskLevel.READ_ONLY

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }


class ToolCallRequest(BaseModel):
    """Normalized model tool invocation."""

    model_config = ConfigDict(extra="forbid")

    call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolExecutionResult(BaseModel):
    """Dual-channel tool output: model_view feeds next LLM step, ui_view is safe for public clients."""

    model_config = ConfigDict(extra="forbid")

    call_id: str
    tool_name: str
    ok: bool = True
    error: str | None = None
    model_view: str
    ui_view: dict[str, Any] = Field(default_factory=dict)
    truncated: bool = False
    spilled_file_id: str | None = None
    has_more: bool = False
    next_offset: int | None = None
    source_refs: list[dict[str, Any]] = Field(default_factory=list)
    duration_ms: int = 0


class ApprovalRequest(BaseModel):
    """Persisted human-in-the-loop approval record pausing a turn before a guarded tool runs."""

    model_config = ConfigDict(extra="forbid")

    approval_id: str
    thread_id: str
    turn_id: str
    call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    reason: str
    status: Literal["pending", "approved", "rejected"] = "pending"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    resolved_at: datetime | None = None


class ApprovalResolution(BaseModel):
    """Caller decision resuming a paused turn; scope='session' is kept in-memory only (never persisted)."""

    model_config = ConfigDict(extra="forbid")

    approval_id: str
    approved: bool
    scope: Literal["once", "session"] = "once"
    reason: str = ""


class TodoItem(BaseModel):
    """Structured multi-step task item tracked per thread (DSH tool-todo / Claude Code TodoWrite)."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1, max_length=500)
    status: Literal["pending", "in_progress", "completed", "cancelled"] = "pending"
    priority: Literal["low", "medium", "high"] = "medium"
