"""Thread, Turn, TurnBudget, and TurnRequest contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .actor import ActorScope
from .context import ContextSlotBudget, ExplicitContext, ImplicitContextRef, TokenUsage
from .events import TurnStatus
from .tool import PermissionMode


class TurnBudget(BaseModel):
    """Execution guardrails preventing runaway tool loops or unbounded context growth."""

    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(default=10, ge=1, le=50)
    max_tool_calls: int = Field(default=20, ge=1, le=100)
    max_subagent_depth: int = Field(default=1, ge=0, le=3)
    context: ContextSlotBudget = Field(default_factory=ContextSlotBudget)


class Thread(BaseModel):
    """Persistent conversation thread owned strictly by ActorScope."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    owner_key: str
    app_id: str = "personal_assistant"
    title: str = "New Thread"
    permission_mode: PermissionMode = PermissionMode.DEFAULT
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Turn(BaseModel):
    """Single user-initiated execution turn within a thread."""

    model_config = ConfigDict(extra="forbid")

    turn_id: str
    thread_id: str
    owner_key: str
    app_id: str
    status: TurnStatus = TurnStatus.RUNNING
    user_message: str
    reply: str = ""
    reasoning_summary: str = ""
    usage: TokenUsage = Field(default_factory=TokenUsage)
    steps: int = 0
    error: str | None = None
    idempotency_key: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TurnRequest(BaseModel):
    """Unified request envelope from HTTP, SSE, CLI, or future mobile/channel adapters."""

    model_config = ConfigDict(extra="forbid")

    actor: ActorScope
    thread_id: str
    app_id: str = "personal_assistant"
    explicit_context: ExplicitContext
    implicit_context: ImplicitContextRef = Field(default_factory=ImplicitContextRef)
    permission_mode: PermissionMode | None = None
    budget: TurnBudget = Field(default_factory=TurnBudget)
    idempotency_key: str | None = Field(default=None, max_length=128)
    model_override: str | None = None
