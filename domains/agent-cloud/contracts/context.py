"""Context slot budgets, explicit/implicit inputs, token usage, and compaction contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ImageAttachmentRef(BaseModel):
    """Durable, content-addressed image reference (DSH attachment pattern: never inline raw base64 in event logs)."""

    model_config = ConfigDict(extra="forbid")

    attachment_id: str
    owner_key: str
    filename: str
    media_type: str
    bytes: int = Field(ge=0)
    width: int = Field(ge=0)
    height: int = Field(ge=0)
    sha256: str
    vision_summary_file_id: str | None = None
    created_at: str = ""


class ExplicitContext(BaseModel):
    """User-provided input for the current turn."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=100_000)
    file_ids: list[str] = Field(default_factory=list)
    image_ids: list[str] = Field(default_factory=list)
    selected_refs: list[dict[str, str]] = Field(
        default_factory=list,
        description="Explicit references selected by the user (e.g. {'kind': 'report', 'id': '...'}).",
    )


class ImplicitContextRef(BaseModel):
    """Lightweight platform surface reference resolved server-side by app context providers."""

    model_config = ConfigDict(extra="forbid")

    surface: str = Field(default="standalone", max_length=64)
    active_refs: list[dict[str, str]] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ContextSlotBudget(BaseModel):
    """Per-slot character/token caps so no single slot silently starves system rules or user input."""

    model_config = ConfigDict(extra="forbid")

    max_context_tokens: int = Field(default=64_000, ge=1_024)
    reserve_output_tokens: int = Field(default=4_096, ge=256)
    compaction_trigger_ratio: float = Field(default=0.78, gt=0.1, lt=0.98)
    memory_max_chars: int = Field(default=4_000, ge=200)
    implicit_context_max_chars: int = Field(default=4_000, ge=200)
    document_inline_max_chars: int = Field(default=24_000, ge=500)
    history_max_messages: int = Field(default=24, ge=2)


class TokenUsage(BaseModel):
    """Normalized model token accounting; tracks whether figures are authoritative or estimated."""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_prompt_tokens: int = 0
    authoritative: bool = False

    def add(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
            cached_prompt_tokens=self.cached_prompt_tokens + other.cached_prompt_tokens,
            authoritative=self.authoritative or other.authoritative,
        )


class CompactionRecord(BaseModel):
    """Auditable structured summary emitted when thread history exceeds context budget."""

    model_config = ConfigDict(extra="forbid")

    compaction_id: str
    thread_id: str
    summary: str
    compacted_message_count: int = Field(ge=1)
    preserved_tail_count: int = Field(ge=0)
    trigger_reason: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AssembledContext(BaseModel):
    """Output of ContextBuilder separating cacheable static prefix from dynamic per-turn state."""

    model_config = ConfigDict(extra="forbid")

    system_static_prefix: str
    system_dynamic_tail: str = ""
    messages: list[dict[str, Any]] = Field(default_factory=list)
    estimated_tokens: int = 0
    truncated_slots: list[str] = Field(default_factory=list)
    complete: bool = True
    document_notices: list[dict[str, Any]] = Field(default_factory=list)
