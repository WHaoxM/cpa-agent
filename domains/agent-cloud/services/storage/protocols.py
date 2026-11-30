"""Persistence protocols decoupling AgentHarness from concrete databases (SQLite/MySQL/Postgres)."""

from __future__ import annotations

from typing import Any, Protocol

from contracts import (
    ActorScope,
    ApprovalRequest,
    CompactionRecord,
    ItemEvent,
    PermissionMode,
    Thread,
    TodoItem,
    Turn,
)


class ThreadStore(Protocol):
    """Authoritative owner-scoped persistence for threads, turns, events, approvals, todos, and idempotency."""

    def create_thread(
        self,
        actor: ActorScope,
        *,
        app_id: str,
        title: str = "New Thread",
        permission_mode: PermissionMode = PermissionMode.DEFAULT,
        metadata: dict[str, Any] | None = None,
    ) -> Thread: ...

    def get_thread(self, actor: ActorScope, thread_id: str) -> Thread | None: ...

    def list_threads(self, actor: ActorScope, *, limit: int = 50) -> list[Thread]: ...

    def update_thread_permission_mode(self, actor: ActorScope, thread_id: str, mode: PermissionMode) -> Thread | None: ...

    def create_turn(self, turn: Turn) -> Turn: ...

    def update_turn(self, turn: Turn) -> Turn: ...

    def get_turn(self, actor: ActorScope, turn_id: str) -> Turn | None: ...

    def list_turns(self, actor: ActorScope, thread_id: str) -> list[Turn]: ...

    def get_turn_by_idempotency_key(self, actor: ActorScope, thread_id: str, idempotency_key: str) -> Turn | None: ...

    def append_event(self, event: ItemEvent) -> ItemEvent: ...

    def next_event_seq(self, thread_id: str) -> int: ...

    def list_events(self, actor: ActorScope, thread_id: str, *, after_seq: int = 0, turn_id: str | None = None) -> list[ItemEvent]: ...

    def save_compaction(self, actor: ActorScope, record: CompactionRecord) -> CompactionRecord: ...

    def get_latest_compaction(self, actor: ActorScope, thread_id: str) -> CompactionRecord | None: ...

    def save_pending_approval(self, actor: ActorScope, approval: ApprovalRequest, resume_state: dict[str, Any]) -> None: ...

    def get_pending_approval(self, actor: ActorScope, approval_id: str) -> tuple[ApprovalRequest, dict[str, Any]] | None: ...

    def resolve_approval(self, actor: ActorScope, approval_id: str, *, approved: bool) -> ApprovalRequest | None: ...

    def create_user_input(self, req: Any, *, resume_state: dict[str, Any]) -> Any: ...

    def get_pending_user_input(self, actor: ActorScope, input_id: str) -> tuple[Any, dict[str, Any]] | None: ...

    def resolve_user_input(self, actor: ActorScope, input_id: str, *, answers: dict[str, list[str]]) -> Any | None: ...

    def save_todos(self, actor: ActorScope, thread_id: str, todos: list[TodoItem]) -> list[TodoItem]: ...

    def get_todos(self, actor: ActorScope, thread_id: str) -> list[TodoItem]: ...

    def set_thread_memory_snapshot(self, actor: ActorScope, thread_id: str, snapshot: str) -> None: ...

    def get_thread_memory_snapshot(self, actor: ActorScope, thread_id: str) -> str | None: ...

    def search_turns_fts(
        self,
        actor: ActorScope,
        *,
        query: str,
        thread_id: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]: ...

    def record_audit_event(
        self,
        *,
        actor: ActorScope,
        thread_id: str,
        turn_id: str,
        tool_name: str,
        decision: str,
        ok: bool,
        duration_ms: int,
        detail: dict[str, Any],
    ) -> None: ...

    def list_audit_events(self, actor: ActorScope, thread_id: str) -> list[dict[str, Any]]: ...
