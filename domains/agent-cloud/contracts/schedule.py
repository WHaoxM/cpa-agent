"""Proactive scheduler, cron, heartbeat, and inbox contracts adapted from Hermes `cron/`."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ScheduleKind = Literal["interval", "cron", "once", "heartbeat"]
InboxFeedbackAction = Literal["useful", "too_shallow", "dismiss", "mute"]


class ScheduledJob(BaseModel):
    """Owner-scoped recurring, one-shot, or heartbeat proactive job persisted in SQLite."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    owner_key: str
    tenant_id: str = "default"
    user_id: str
    name: str = Field(min_length=1, max_length=120)
    schedule_kind: ScheduleKind
    schedule_expr: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=8000)
    timezone: str = Field(default="UTC", max_length=64)
    thread_id: str | None = None
    enabled: bool = True
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    last_status: str = ""
    last_error: str = ""
    run_count: int = 0
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ProactiveInboxItem(BaseModel):
    """Durable proactive notification/result delivered by a scheduled task or heartbeat."""

    model_config = ConfigDict(extra="forbid")

    item_id: str
    owner_key: str
    job_id: str
    job_name: str
    thread_id: str
    turn_id: str
    title: str
    content: str
    cards: list[dict[str, Any]] = Field(default_factory=list)
    topic_tag: str = "general"
    read: bool = False
    feedback_action: InboxFeedbackAction | None = None
    feedback_note: str = ""
    feedback_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
