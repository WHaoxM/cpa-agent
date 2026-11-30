"""Zero-dependency SQLite (WAL) implementation of ThreadStore with strict owner isolation."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from contracts import (
    ActorScope,
    ApprovalRequest,
    CompactionRecord,
    EventType,
    ItemEvent,
    ItemType,
    PermissionMode,
    Thread,
    TodoItem,
    TokenUsage,
    Turn,
    TurnStatus,
    UserInputQuestion,
    UserInputRequest,
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _parse_iso(raw: str) -> datetime:
    return datetime.fromisoformat(raw)


class SQLiteThreadStore:
    """Thread-safe SQLite WAL persistence for agent-cloud."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self._db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS threads (
                    thread_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    app_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    permission_mode TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_threads_owner ON threads(owner_key, updated_at DESC);

                CREATE TABLE IF NOT EXISTS turns (
                    turn_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    owner_key TEXT NOT NULL,
                    app_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    user_message TEXT NOT NULL,
                    reply TEXT NOT NULL,
                    reasoning_summary TEXT NOT NULL,
                    usage_json TEXT NOT NULL,
                    steps INTEGER NOT NULL,
                    error TEXT,
                    idempotency_key TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (thread_id) REFERENCES threads(thread_id) ON DELETE CASCADE
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_turns_idem
                    ON turns(owner_key, thread_id, idempotency_key)
                    WHERE idempotency_key IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_turns_thread ON turns(thread_id, created_at ASC);

                CREATE TABLE IF NOT EXISTS item_events (
                    thread_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    turn_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    item_id TEXT,
                    item_type TEXT,
                    delta TEXT,
                    payload_json TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    PRIMARY KEY (thread_id, seq),
                    FOREIGN KEY (thread_id) REFERENCES threads(thread_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_events_turn ON item_events(turn_id, seq ASC);

                CREATE TABLE IF NOT EXISTS compactions (
                    compaction_id TEXT PRIMARY KEY,
                    thread_id TEXT NOT NULL,
                    owner_key TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    compacted_message_count INTEGER NOT NULL,
                    preserved_tail_count INTEGER NOT NULL,
                    trigger_reason TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_compactions_thread ON compactions(thread_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    thread_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    call_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    status TEXT NOT NULL,
                    resume_state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS user_inputs (
                    input_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    thread_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    call_id TEXT NOT NULL,
                    questions_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    answers_json TEXT NOT NULL DEFAULT '{}',
                    resume_state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    audit_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    thread_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    duration_ms INTEGER NOT NULL,
                    detail_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_thread ON audit_events(owner_key, thread_id, created_at ASC);

                CREATE TABLE IF NOT EXISTS thread_todos (
                    thread_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    todos_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (thread_id) REFERENCES threads(thread_id) ON DELETE CASCADE
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(
                    turn_id UNINDEXED,
                    thread_id UNINDEXED,
                    owner_key UNINDEXED,
                    app_id UNINDEXED,
                    user_message,
                    reply,
                    tokenize='unicode61'
                );
                """
            )

    def create_thread(
        self,
        actor: ActorScope,
        *,
        app_id: str,
        title: str = "New Thread",
        permission_mode: PermissionMode = PermissionMode.DEFAULT,
        metadata: dict[str, Any] | None = None,
    ) -> Thread:
        now = _utc_now()
        thread = Thread(
            thread_id=f"thr_{uuid.uuid4().hex[:16]}",
            owner_key=actor.owner_key,
            app_id=app_id,
            title=title,
            permission_mode=permission_mode,
            metadata=metadata or {},
            created_at=now,
            updated_at=now,
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO threads (thread_id, owner_key, app_id, title, permission_mode, metadata_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    thread.thread_id,
                    thread.owner_key,
                    thread.app_id,
                    thread.title,
                    thread.permission_mode.value,
                    json.dumps(thread.metadata, ensure_ascii=False),
                    _iso(thread.created_at),
                    _iso(thread.updated_at),
                ),
            )
        return thread

    def _row_to_thread(self, row: sqlite3.Row) -> Thread:
        return Thread(
            thread_id=row["thread_id"],
            owner_key=row["owner_key"],
            app_id=row["app_id"],
            title=row["title"],
            permission_mode=PermissionMode(row["permission_mode"]),
            metadata=json.loads(row["metadata_json"]),
            created_at=_parse_iso(row["created_at"]),
            updated_at=_parse_iso(row["updated_at"]),
        )

    def get_thread(self, actor: ActorScope, thread_id: str) -> Thread | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM threads WHERE thread_id = ? AND owner_key = ?",
                (thread_id, actor.owner_key),
            ).fetchone()
            return self._row_to_thread(row) if row else None

    def list_threads(self, actor: ActorScope, *, limit: int = 50) -> list[Thread]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM threads WHERE owner_key = ? ORDER BY updated_at DESC LIMIT ?",
                (actor.owner_key, limit),
            ).fetchall()
            return [self._row_to_thread(r) for r in rows]

    def update_thread_permission_mode(self, actor: ActorScope, thread_id: str, mode: PermissionMode) -> Thread | None:
        now = _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE threads SET permission_mode = ?, updated_at = ? WHERE thread_id = ? AND owner_key = ?",
                (mode.value, _iso(now), thread_id, actor.owner_key),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM threads WHERE thread_id = ? AND owner_key = ?",
                (thread_id, actor.owner_key),
            ).fetchone()
            return self._row_to_thread(row) if row else None

    def _row_to_turn(self, row: sqlite3.Row) -> Turn:
        return Turn(
            turn_id=row["turn_id"],
            thread_id=row["thread_id"],
            owner_key=row["owner_key"],
            app_id=row["app_id"],
            status=TurnStatus(row["status"]),
            user_message=row["user_message"],
            reply=row["reply"],
            reasoning_summary=row["reasoning_summary"],
            usage=TokenUsage.model_validate_json(row["usage_json"]),
            steps=row["steps"],
            error=row["error"],
            idempotency_key=row["idempotency_key"],
            created_at=_parse_iso(row["created_at"]),
            updated_at=_parse_iso(row["updated_at"]),
        )

    def create_turn(self, turn: Turn) -> Turn:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO turns (
                    turn_id, thread_id, owner_key, app_id, status, user_message,
                    reply, reasoning_summary, usage_json, steps, error, idempotency_key,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    turn.turn_id,
                    turn.thread_id,
                    turn.owner_key,
                    turn.app_id,
                    turn.status.value,
                    turn.user_message,
                    turn.reply,
                    turn.reasoning_summary,
                    turn.usage.model_dump_json(),
                    turn.steps,
                    turn.error,
                    turn.idempotency_key,
                    _iso(turn.created_at),
                    _iso(turn.updated_at),
                ),
            )
            conn.execute(
                "UPDATE threads SET updated_at = ? WHERE thread_id = ?",
                (_iso(turn.updated_at), turn.thread_id),
            )
            conn.execute("DELETE FROM turns_fts WHERE turn_id = ?", (turn.turn_id,))
            conn.execute(
                """
                INSERT INTO turns_fts (turn_id, thread_id, owner_key, app_id, user_message, reply)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (turn.turn_id, turn.thread_id, turn.owner_key, turn.app_id, turn.user_message, turn.reply),
            )
        return turn

    def update_turn(self, turn: Turn) -> Turn:
        turn.updated_at = _utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE turns
                SET status = ?, reply = ?, reasoning_summary = ?, usage_json = ?, steps = ?, error = ?, updated_at = ?
                WHERE turn_id = ? AND owner_key = ?
                """,
                (
                    turn.status.value,
                    turn.reply,
                    turn.reasoning_summary,
                    turn.usage.model_dump_json(),
                    turn.steps,
                    turn.error,
                    _iso(turn.updated_at),
                    turn.turn_id,
                    turn.owner_key,
                ),
            )
            conn.execute(
                "UPDATE threads SET updated_at = ? WHERE thread_id = ?",
                (_iso(turn.updated_at), turn.thread_id),
            )
            conn.execute("DELETE FROM turns_fts WHERE turn_id = ?", (turn.turn_id,))
            conn.execute(
                """
                INSERT INTO turns_fts (turn_id, thread_id, owner_key, app_id, user_message, reply)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (turn.turn_id, turn.thread_id, turn.owner_key, turn.app_id, turn.user_message, turn.reply),
            )
        return turn

    def get_turn(self, actor: ActorScope, turn_id: str) -> Turn | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM turns WHERE turn_id = ? AND owner_key = ?",
                (turn_id, actor.owner_key),
            ).fetchone()
            return self._row_to_turn(row) if row else None

    def list_turns(self, actor: ActorScope, thread_id: str) -> list[Turn]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM turns WHERE thread_id = ? AND owner_key = ? ORDER BY created_at ASC",
                (thread_id, actor.owner_key),
            ).fetchall()
            return [self._row_to_turn(r) for r in rows]

    def get_turn_by_idempotency_key(self, actor: ActorScope, thread_id: str, idempotency_key: str) -> Turn | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM turns
                WHERE owner_key = ? AND thread_id = ? AND idempotency_key = ?
                """,
                (actor.owner_key, thread_id, idempotency_key),
            ).fetchone()
            return self._row_to_turn(row) if row else None

    def next_event_seq(self, thread_id: str) -> int:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS max_seq FROM item_events WHERE thread_id = ?",
                (thread_id,),
            ).fetchone()
            return int(row["max_seq"]) + 1

    def append_event(self, event: ItemEvent) -> ItemEvent:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO item_events (
                    thread_id, seq, turn_id, event_type, item_id, item_type, delta, payload_json, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.thread_id,
                    event.seq,
                    event.turn_id,
                    event.event_type.value,
                    event.item_id,
                    event.item_type.value if event.item_type else None,
                    event.delta,
                    json.dumps(event.payload, ensure_ascii=False),
                    _iso(event.timestamp),
                ),
            )
        return event

    def list_events(
        self,
        actor: ActorScope,
        thread_id: str,
        *,
        after_seq: int = 0,
        turn_id: str | None = None,
    ) -> list[ItemEvent]:
        if self.get_thread(actor, thread_id) is None:
            return []
        with self._connect() as conn:
            if turn_id:
                rows = conn.execute(
                    """
                    SELECT * FROM item_events
                    WHERE thread_id = ? AND seq > ? AND turn_id = ?
                    ORDER BY seq ASC
                    """,
                    (thread_id, after_seq, turn_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM item_events
                    WHERE thread_id = ? AND seq > ?
                    ORDER BY seq ASC
                    """,
                    (thread_id, after_seq),
                ).fetchall()
            return [
                ItemEvent(
                    seq=r["seq"],
                    thread_id=r["thread_id"],
                    turn_id=r["turn_id"],
                    event_type=EventType(r["event_type"]),
                    item_id=r["item_id"],
                    item_type=ItemType(r["item_type"]) if r["item_type"] else None,
                    delta=r["delta"],
                    payload=json.loads(r["payload_json"]),
                    timestamp=_parse_iso(r["timestamp"]),
                )
                for r in rows
            ]

    def save_compaction(self, actor: ActorScope, record: CompactionRecord) -> CompactionRecord:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO compactions (
                    compaction_id, thread_id, owner_key, summary,
                    compacted_message_count, preserved_tail_count, trigger_reason, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.compaction_id,
                    record.thread_id,
                    actor.owner_key,
                    record.summary,
                    record.compacted_message_count,
                    record.preserved_tail_count,
                    record.trigger_reason,
                    _iso(record.created_at),
                ),
            )
        return record

    def get_latest_compaction(self, actor: ActorScope, thread_id: str) -> CompactionRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM compactions
                WHERE thread_id = ? AND owner_key = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (thread_id, actor.owner_key),
            ).fetchone()
            if not row:
                return None
            return CompactionRecord(
                compaction_id=row["compaction_id"],
                thread_id=row["thread_id"],
                summary=row["summary"],
                compacted_message_count=row["compacted_message_count"],
                preserved_tail_count=row["preserved_tail_count"],
                trigger_reason=row["trigger_reason"],
                created_at=_parse_iso(row["created_at"]),
            )

    def save_pending_approval(self, actor: ActorScope, approval: ApprovalRequest, resume_state: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    approval_id, owner_key, thread_id, turn_id, call_id, tool_name,
                    arguments_json, reason, status, resume_state_json, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval.approval_id,
                    actor.owner_key,
                    approval.thread_id,
                    approval.turn_id,
                    approval.call_id,
                    approval.tool_name,
                    json.dumps(approval.arguments, ensure_ascii=False),
                    approval.reason,
                    approval.status,
                    json.dumps(resume_state, ensure_ascii=False),
                    _iso(approval.created_at),
                    _iso(approval.resolved_at) if approval.resolved_at else None,
                ),
            )

    def get_pending_approval(self, actor: ActorScope, approval_id: str) -> tuple[ApprovalRequest, dict[str, Any]] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ? AND owner_key = ?",
                (approval_id, actor.owner_key),
            ).fetchone()
            if not row:
                return None
            approval = ApprovalRequest(
                approval_id=row["approval_id"],
                thread_id=row["thread_id"],
                turn_id=row["turn_id"],
                call_id=row["call_id"],
                tool_name=row["tool_name"],
                arguments=json.loads(row["arguments_json"]),
                reason=row["reason"],
                status=row["status"],
                created_at=_parse_iso(row["created_at"]),
                resolved_at=_parse_iso(row["resolved_at"]) if row["resolved_at"] else None,
            )
            return approval, json.loads(row["resume_state_json"])

    def resolve_approval(self, actor: ActorScope, approval_id: str, *, approved: bool) -> ApprovalRequest | None:
        now = _utc_now()
        status = "approved" if approved else "rejected"
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE approvals SET status = ?, resolved_at = ?
                WHERE approval_id = ? AND owner_key = ? AND status = 'pending'
                """,
                (status, _iso(now), approval_id, actor.owner_key),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ? AND owner_key = ?",
                (approval_id, actor.owner_key),
            ).fetchone()
            return ApprovalRequest(
                approval_id=row["approval_id"],
                thread_id=row["thread_id"],
                turn_id=row["turn_id"],
                call_id=row["call_id"],
                tool_name=row["tool_name"],
                arguments=json.loads(row["arguments_json"]),
                reason=row["reason"],
                status=row["status"],
                created_at=_parse_iso(row["created_at"]),
                resolved_at=_parse_iso(row["resolved_at"]) if row["resolved_at"] else None,
            )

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
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_events (
                    audit_id, owner_key, thread_id, turn_id, tool_name, decision, ok, duration_ms, detail_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"aud_{uuid.uuid4().hex[:16]}",
                    actor.owner_key,
                    thread_id,
                    turn_id,
                    tool_name,
                    decision,
                    1 if ok else 0,
                    duration_ms,
                    json.dumps(detail, ensure_ascii=False),
                    _iso(_utc_now()),
                ),
            )

    def list_audit_events(self, actor: ActorScope, thread_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_events WHERE owner_key = ? AND thread_id = ? ORDER BY created_at ASC",
                (actor.owner_key, thread_id),
            ).fetchall()
            return [
                {
                    "audit_id": r["audit_id"],
                    "thread_id": r["thread_id"],
                    "turn_id": r["turn_id"],
                    "tool_name": r["tool_name"],
                    "decision": r["decision"],
                    "ok": bool(r["ok"]),
                    "duration_ms": r["duration_ms"],
                    "detail": json.loads(r["detail_json"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def save_todos(self, actor: ActorScope, thread_id: str, todos: list[TodoItem]) -> list[TodoItem]:
        if self.get_thread(actor, thread_id) is None:
            raise PermissionError(f"Thread {thread_id!r} not found or not owned by caller.")
        payload = json.dumps([t.model_dump() for t in todos], ensure_ascii=False)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO thread_todos (thread_id, owner_key, todos_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(thread_id) DO UPDATE SET todos_json = excluded.todos_json, updated_at = excluded.updated_at
                """,
                (thread_id, actor.owner_key, payload, _iso(_utc_now())),
            )
        return todos

    def get_todos(self, actor: ActorScope, thread_id: str) -> list[TodoItem]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT todos_json FROM thread_todos WHERE thread_id = ? AND owner_key = ?",
                (thread_id, actor.owner_key),
            ).fetchone()
            if not row:
                return []
            return [TodoItem.model_validate(item) for item in json.loads(row["todos_json"])]

    def set_thread_memory_snapshot(self, actor: ActorScope, thread_id: str, snapshot: str) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM threads WHERE thread_id = ? AND owner_key = ?",
                (thread_id, actor.owner_key),
            ).fetchone()
            if not row:
                return
            meta = json.loads(row["metadata_json"])
            meta["_frozen_memory_snapshot"] = snapshot
            conn.execute(
                "UPDATE threads SET metadata_json = ? WHERE thread_id = ? AND owner_key = ?",
                (json.dumps(meta, ensure_ascii=False), thread_id, actor.owner_key),
            )

    def get_thread_memory_snapshot(self, actor: ActorScope, thread_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM threads WHERE thread_id = ? AND owner_key = ?",
                (thread_id, actor.owner_key),
            ).fetchone()
            if not row:
                return None
            meta = json.loads(row["metadata_json"])
            val = meta.get("_frozen_memory_snapshot")
            return str(val) if isinstance(val, str) else None

    def search_turns_fts(
        self,
        actor: ActorScope,
        *,
        query: str,
        thread_id: str | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Hermes-style SQLite FTS5 cross-session search (owner-scoped, hides internal subagent threads)."""
        raw_q = query.strip()
        if not raw_q:
            return []
        safe_tokens = [tok.replace('"', "") for tok in raw_q.split() if tok.strip()]
        fts_expr = " ".join(f'"{t}"' for t in safe_tokens) if safe_tokens else f'"{raw_q}"'
        max_rows = max(1, min(limit, 30))

        with self._connect() as conn:
            params: list[Any] = [fts_expr, actor.owner_key]
            thread_clause = ""
            if thread_id:
                thread_clause = " AND f.thread_id = ?"
                params.append(thread_id)
            params.append(max_rows)
            try:
                rows = conn.execute(
                    f"""
                    SELECT f.turn_id, f.thread_id, t.title, tr.user_message, tr.reply, tr.created_at,
                           bm25(turns_fts) AS rank
                    FROM turns_fts f
                    JOIN turns tr ON tr.turn_id = f.turn_id
                    JOIN threads t ON t.thread_id = f.thread_id
                    WHERE turns_fts MATCH ? AND f.owner_key = ? AND f.app_id != 'subagent'{thread_clause}
                    ORDER BY rank ASC, tr.created_at DESC
                    LIMIT ?
                    """,
                    tuple(params),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []

            # CJK substring fallback (unicode61 tokenizes CJK by whitespace; LIKE guarantees Chinese phrase recall).
            if not rows:
                like_val = f"%{raw_q}%"
                fb_params: list[Any] = [actor.owner_key, like_val, like_val]
                fb_thread = ""
                if thread_id:
                    fb_thread = " AND tr.thread_id = ?"
                    fb_params.append(thread_id)
                fb_params.append(max_rows)
                rows = conn.execute(
                    f"""
                    SELECT tr.turn_id, tr.thread_id, t.title, tr.user_message, tr.reply, tr.created_at, 0.0 AS rank
                    FROM turns tr
                    JOIN threads t ON t.thread_id = tr.thread_id
                    WHERE tr.owner_key = ? AND tr.app_id != 'subagent'
                      AND (tr.user_message LIKE ? OR tr.reply LIKE ?){fb_thread}
                    ORDER BY tr.created_at DESC
                    LIMIT ?
                    """,
                    tuple(fb_params),
                ).fetchall()

            return [
                {
                    "turn_id": r["turn_id"],
                    "thread_id": r["thread_id"],
                    "thread_title": r["title"],
                    "user_message": str(r["user_message"])[:800],
                    "reply": str(r["reply"])[:1200],
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def create_user_input(
        self,
        req: UserInputRequest,
        *,
        resume_state: dict[str, Any],
    ) -> UserInputRequest:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_inputs (
                    input_id, owner_key, thread_id, turn_id, call_id,
                    questions_json, status, answers_json, resume_state_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    req.input_id,
                    req.owner_key,
                    req.thread_id,
                    req.turn_id,
                    req.call_id,
                    json.dumps([q.model_dump(mode="json") for q in req.questions], ensure_ascii=False),
                    req.status,
                    json.dumps(req.answers, ensure_ascii=False),
                    json.dumps(resume_state, ensure_ascii=False),
                    _iso(req.created_at),
                ),
            )
        return req

    def get_pending_user_input(
        self,
        actor: ActorScope,
        input_id: str,
    ) -> tuple[UserInputRequest, dict[str, Any]] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_inputs WHERE input_id = ? AND owner_key = ? AND status = 'pending'",
                (input_id, actor.owner_key),
            ).fetchone()
        if row is None:
            return None
        req = UserInputRequest(
            input_id=row["input_id"],
            owner_key=row["owner_key"],
            thread_id=row["thread_id"],
            turn_id=row["turn_id"],
            call_id=row["call_id"],
            questions=[UserInputQuestion.model_validate(q) for q in json.loads(row["questions_json"])],
            status=row["status"],
            answers=json.loads(row["answers_json"] or "{}"),
            created_at=_parse_iso(row["created_at"]),
            resolved_at=_parse_iso(row["resolved_at"]) if row["resolved_at"] else None,
        )
        return req, json.loads(row["resume_state_json"])

    def resolve_user_input(
        self,
        actor: ActorScope,
        input_id: str,
        *,
        answers: dict[str, list[str]],
    ) -> UserInputRequest | None:
        now = _utc_now()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_inputs WHERE input_id = ? AND owner_key = ?",
                (input_id, actor.owner_key),
            ).fetchone()
            if row is None or row["status"] != "pending":
                return None
            # Mask secret answers in persisted DB record while still returning them to live turn loop
            questions = [UserInputQuestion.model_validate(q) for q in json.loads(row["questions_json"])]
            secret_ids = {q.id for q in questions if q.is_secret}
            persisted_answers = {
                k: (["[redacted-secret]"] if k in secret_ids else v)
                for k, v in answers.items()
            }
            conn.execute(
                "UPDATE user_inputs SET status = 'answered', answers_json = ?, resolved_at = ? WHERE input_id = ?",
                (json.dumps(persisted_answers, ensure_ascii=False), _iso(now), input_id),
            )
        return UserInputRequest(
            input_id=row["input_id"],
            owner_key=row["owner_key"],
            thread_id=row["thread_id"],
            turn_id=row["turn_id"],
            call_id=row["call_id"],
            questions=questions,
            status="answered",
            answers=persisted_answers,
            created_at=_parse_iso(row["created_at"]),
            resolved_at=now,
        )

