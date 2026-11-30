"""Structured user interaction contracts adapted from Codex `request_user_input.rs` & rich UI Cards."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class UserInputOption(BaseModel):
    """Single selectable option in a structured `ask_user` question."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)


class UserInputQuestion(BaseModel):
    """Structured question rendered by Web/Mobile/CLI when the agent invokes `ask_user`."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    header: str = Field(default="", max_length=80)
    question: str = Field(min_length=1, max_length=1000)
    options: list[UserInputOption] = Field(default_factory=list)
    is_other: bool = True
    is_secret: bool = False
    multi_select: bool = False


class UserInputRequest(BaseModel):
    """Durable pending structured user-input pause persisted across process restarts."""

    model_config = ConfigDict(extra="forbid")

    input_id: str
    thread_id: str
    turn_id: str
    call_id: str
    owner_key: str
    questions: list[UserInputQuestion] = Field(min_length=1)
    status: Literal["pending", "answered", "cancelled"] = "pending"
    answers: dict[str, list[str]] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    resolved_at: datetime | None = None


class UserInputResponse(BaseModel):
    """User's structured answers to resume a turn paused on `ask_user`."""

    model_config = ConfigDict(extra="forbid")

    input_id: str
    answers: dict[str, list[str]] = Field(default_factory=dict)


class UICardBlock(BaseModel):
    """Structured rich UI card emitted by `emit_card` for Personal Agent apps (plan, checklist, comparison, summary)."""

    model_config = ConfigDict(extra="forbid")

    card_type: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(default="", max_length=1000)
    data: dict[str, Any] = Field(default_factory=dict)
    actions: list[dict[str, str]] = Field(default_factory=list)
