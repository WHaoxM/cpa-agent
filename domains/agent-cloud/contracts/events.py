"""Codex-aligned Thread -> Turn -> ItemEvent stream and folded PublicTurn contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .context import TokenUsage


class TurnStatus(str, Enum):
    RUNNING = "running"
    AWAITING_APPROVAL = "awaiting_approval"
    AWAITING_INPUT = "awaiting_input"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class EventType(str, Enum):
    TURN_STARTED = "turn.started"
    ITEM_STARTED = "item.started"
    ITEM_DELTA = "item.delta"
    ITEM_COMPLETED = "item.completed"
    APPROVAL_REQUIRED = "approval.required"
    APPROVAL_RESOLVED = "approval.resolved"
    INPUT_REQUIRED = "input.required"
    INPUT_RESOLVED = "input.resolved"
    COMPACTION_APPLIED = "compaction.applied"
    TURN_COMPLETED = "turn.completed"
    TURN_FAILED = "turn.failed"
    TURN_CANCELLED = "turn.cancelled"


class ItemType(str, Enum):
    MESSAGE = "message"
    REASONING_SUMMARY = "reasoning_summary"
    TOOL_CALL = "tool_call"
    APPROVAL_REQUEST = "approval_request"
    USER_INPUT = "user_input"
    UI_CARD = "ui_card"
    ARTIFACT_REF = "artifact_ref"
    NOTICE = "notice"


class ItemEvent(BaseModel):
    """Single ordered event emitted by AgentHarness and persisted for replay/SSE/JSON folding."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    thread_id: str
    turn_id: str
    event_type: EventType
    item_id: str | None = None
    item_type: ItemType | None = None
    delta: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PublicTurn(BaseModel):
    """Single-source-of-truth public projection folded strictly from ItemEvent stream."""

    model_config = ConfigDict(extra="forbid")

    thread_id: str
    turn_id: str
    status: TurnStatus
    reply: str = ""
    reasoning_summary: str = ""
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    cards: list[dict[str, Any]] = Field(default_factory=list)
    pending_approval: dict[str, Any] | None = None
    pending_input: dict[str, Any] | None = None
    notices: list[dict[str, Any]] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    steps: int = 0
    error: str | None = None
    events: list[ItemEvent] = Field(default_factory=list)
