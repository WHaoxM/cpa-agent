"""Hermes-inspired Curated Persistent Memory backed by SQLite DB + synced Markdown mirrors.

Upstream design lineage (`NousResearch/hermes-agent`, `tools/memory_tool.py`):
- Dual persistence: authoritative SQLite tables (`memory_entries` + `memory_revisions`) synced
  atomically to human-readable `<data_dir>/memory/<tenant>/<user>/{USER.md,MEMORY.md}`.
- Hard character caps (`USER.md <= 1375`, `MEMORY.md <= 2200` by default) with capacity % header:
  refuses writes that overflow instead of silently dropping entries, forcing curation.
- Structured entry operations: `add`, `patch`, `replace`, `remove`, `batch`, plus version rollback.
- Defensive security scan blocking prompt-injection, exfiltration patterns, and invisible Unicode
  before any entry is persisted or injected into the system prompt.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from contracts import ActorScope

MemoryTarget = Literal["user", "memory"]

_TARGET_TO_FILE: dict[str, str] = {
    "user": "USER.md",
    "USER.md": "USER.md",
    "memory": "MEMORY.md",
    "MEMORY.md": "MEMORY.md",
}
_DEFAULT_LIMITS: dict[str, int] = {
    "USER.md": 1375,
    "MEMORY.md": 2200,
}
_SAFE_SEGMENT = re.compile(r"[^A-Za-z0-9._-]+")

# Hermes-style defensive threat patterns scanned before memory persistence or prompt injection.
_INVISIBLE_UNICODE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_THREAT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("prompt_injection", re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE)),
    ("system_override", re.compile(r"</?system>|you\s+are\s+now\s+in\s+developer\s+mode", re.IGNORECASE)),
    ("exfiltration_cmd", re.compile(r"\b(curl|wget)\b[^\n]*(\$[A-Z_]+|\{\{?.*KEY|TOKEN|SECRET)", re.IGNORECASE)),
    ("ssh_backdoor", re.compile(r"authorized_keys|\.ssh/id_rsa", re.IGNORECASE)),
)


def scan_memory_security(text: str) -> str | None:
    """Return threat reason if text triggers prompt-injection/exfiltration/invisible-char scan, else None."""
    if _INVISIBLE_UNICODE_RE.search(text):
        return "Blocked invisible/bidirectional Unicode control characters in memory entry."
    for label, pattern in _THREAT_PATTERNS:
        if pattern.search(text):
            return f"Blocked unsafe memory entry matching security rule '{label}'."
    return None


@dataclass(slots=True)
class MemoryEntry:
    entry_id: str
    content: str
    updated_at: str


@dataclass(slots=True)
class MemorySnapshot:
    name: str
    content: str
    version: int
    sha256: str
    char_count: int = 0
    char_limit: int = 2200
    entries: list[MemoryEntry] = field(default_factory=list)

    @property
    def usage_percent(self) -> int:
        if self.char_limit <= 0:
            return 0
        return min(100, int(round((self.char_count / self.char_limit) * 100)))


class FileMemoryService:
    """SQLite-persisted curated memory store (with Markdown mirror files) & versioned rollback."""

    def __init__(
        self,
        root_dir: str | Path,
        *,
        db_path: str | Path | None = None,
        user_char_limit: int = _DEFAULT_LIMITS["USER.md"],
        memory_char_limit: int = _DEFAULT_LIMITS["MEMORY.md"],
    ) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)
        self._db_path = Path(db_path) if db_path else (self._root / "memory.db")
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._limits = {"USER.md": max(200, user_char_limit), "MEMORY.md": max(200, memory_char_limit)}
        self._lock = threading.RLock()
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(str(self._db_path), timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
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
                CREATE TABLE IF NOT EXISTS memory_entries (
                    entry_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mem_entries_owner
                    ON memory_entries(owner_key, file_name, position ASC);

                CREATE TABLE IF NOT EXISTS memory_revisions (
                    revision_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    entries_json TEXT NOT NULL,
                    rendered_markdown TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    action TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_mem_rev_ver
                    ON memory_revisions(owner_key, file_name, version);
                """
            )

    def _normalize_target(self, name: str) -> str:
        clean = _TARGET_TO_FILE.get(name.strip())
        if clean is None:
            raise ValueError(f"Unsupported memory target {name!r}; allowed: user/USER.md, memory/MEMORY.md")
        return clean

    def _actor_dir(self, actor: ActorScope) -> Path:
        tenant = _SAFE_SEGMENT.sub("_", actor.tenant_id)
        user = _SAFE_SEGMENT.sub("_", actor.user_id)
        target = self._root / tenant / user
        target.mkdir(parents=True, exist_ok=True)
        return target

    @staticmethod
    def _render_entries(entries: list[MemoryEntry]) -> str:
        if not entries:
            return ""
        return "\n".join(f"- {e.content.strip()}" for e in entries if e.content.strip()) + "\n"

    def _sync_markdown_mirror(self, actor: ActorScope, file_name: str, rendered: str) -> Path:
        path = self._actor_dir(actor) / file_name
        tmp = path.with_suffix(".tmp")
        tmp.write_text(rendered, encoding="utf-8")
        tmp.replace(path)
        return path

    def _load_entries(self, conn: sqlite3.Connection, owner_key: str, file_name: str) -> list[MemoryEntry]:
        rows = conn.execute(
            """
            SELECT entry_id, content, updated_at FROM memory_entries
            WHERE owner_key = ? AND file_name = ?
            ORDER BY position ASC
            """,
            (owner_key, file_name),
        ).fetchall()
        return [MemoryEntry(entry_id=r["entry_id"], content=r["content"], updated_at=r["updated_at"]) for r in rows]

    def _latest_version(self, conn: sqlite3.Connection, owner_key: str, file_name: str) -> int:
        row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM memory_revisions WHERE owner_key = ? AND file_name = ?",
            (owner_key, file_name),
        ).fetchone()
        return int(row["v"])

    def _commit_entries(
        self,
        conn: sqlite3.Connection,
        actor: ActorScope,
        file_name: str,
        entries: list[MemoryEntry],
        *,
        action: str,
    ) -> MemorySnapshot:
        rendered = self._render_entries(entries)
        limit = self._limits[file_name]
        if len(rendered) > limit:
            raise ValueError(
                f"{file_name} character limit exceeded ({len(rendered)}/{limit} chars). "
                "Consolidate, shorten, or remove existing entries before adding more."
            )

        now = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "DELETE FROM memory_entries WHERE owner_key = ? AND file_name = ?",
            (actor.owner_key, file_name),
        )
        for pos, entry in enumerate(entries):
            conn.execute(
                """
                INSERT INTO memory_entries (entry_id, owner_key, file_name, position, content, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (entry.entry_id, actor.owner_key, file_name, pos, entry.content, entry.updated_at or now),
            )

        next_ver = self._latest_version(conn, actor.owner_key, file_name) + 1
        digest = hashlib.sha256(rendered.encode("utf-8")).hexdigest()[:16] if rendered else ""
        conn.execute(
            """
            INSERT INTO memory_revisions (
                revision_id, owner_key, file_name, version, entries_json, rendered_markdown, sha256, action, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"mrev_{uuid.uuid4().hex[:14]}",
                actor.owner_key,
                file_name,
                next_ver,
                json.dumps(
                    [{"entry_id": e.entry_id, "content": e.content, "updated_at": e.updated_at} for e in entries],
                    ensure_ascii=False,
                ),
                rendered,
                digest,
                action,
                now,
            ),
        )
        self._sync_markdown_mirror(actor, file_name, rendered)
        return MemorySnapshot(
            name=file_name,
            content=rendered,
            version=next_ver,
            sha256=digest,
            char_count=len(rendered),
            char_limit=limit,
            entries=entries,
        )

    def read(self, actor: ActorScope, name: str) -> MemorySnapshot:
        file_name = self._normalize_target(name)
        limit = self._limits[file_name]
        with self._connect() as conn:
            entries = self._load_entries(conn, actor.owner_key, file_name)
            version = self._latest_version(conn, actor.owner_key, file_name)
            rendered = self._render_entries(entries)
            digest = hashlib.sha256(rendered.encode("utf-8")).hexdigest()[:16] if rendered else ""
            return MemorySnapshot(
                name=file_name,
                content=rendered,
                version=version,
                sha256=digest,
                char_count=len(rendered),
                char_limit=limit,
                entries=entries,
            )

    def list_revisions(self, actor: ActorScope, name: str, *, limit: int = 20) -> list[dict[str, Any]]:
        file_name = self._normalize_target(name)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT revision_id, version, sha256, action, created_at, length(rendered_markdown) AS chars
                FROM memory_revisions
                WHERE owner_key = ? AND file_name = ?
                ORDER BY version DESC LIMIT ?
                """,
                (actor.owner_key, file_name, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def mutate(
        self,
        actor: ActorScope,
        *,
        target: str,
        action: Literal["add", "patch", "replace", "remove"],
        content: str = "",
        old_text: str = "",
    ) -> MemorySnapshot:
        """Hermes-style curated entry mutation (add / patch / replace / remove) with security scan & hard cap."""
        file_name = self._normalize_target(target)
        now = datetime.now(timezone.utc).isoformat()

        if action in {"add", "patch", "replace"}:
            clean_content = content.strip()
            if not clean_content:
                raise ValueError(f"Action {action!r} requires non-empty content.")
            threat = scan_memory_security(clean_content)
            if threat:
                raise PermissionError(threat)
        else:
            clean_content = ""

        with self._connect() as conn:
            entries = self._load_entries(conn, actor.owner_key, file_name)
            if action == "add":
                if any(e.content.strip() == clean_content for e in entries):
                    return self.read(actor, file_name)
                entries.append(MemoryEntry(entry_id=f"mem_{uuid.uuid4().hex[:10]}", content=clean_content, updated_at=now))
            elif action == "replace":
                if not old_text.strip():
                    # Full replace when old_text omitted
                    entries = [
                        MemoryEntry(entry_id=f"mem_{uuid.uuid4().hex[:10]}", content=line.lstrip("- ").strip(), updated_at=now)
                        for line in clean_content.splitlines()
                        if line.strip()
                    ]
                else:
                    idx = self._find_unique_match(entries, old_text)
                    entries[idx] = MemoryEntry(entry_id=entries[idx].entry_id, content=clean_content, updated_at=now)
            elif action == "patch":
                if not old_text.strip():
                    raise ValueError("Action 'patch' requires non-empty old_text.")
                idx = self._find_unique_match(entries, old_text)
                patched = entries[idx].content.replace(old_text, clean_content, 1)
                threat = scan_memory_security(patched)
                if threat:
                    raise PermissionError(threat)
                entries[idx] = MemoryEntry(entry_id=entries[idx].entry_id, content=patched, updated_at=now)
            elif action == "remove":
                if not old_text.strip():
                    raise ValueError("Action 'remove' requires non-empty old_text.")
                idx = self._find_unique_match(entries, old_text)
                entries.pop(idx)
            return self._commit_entries(conn, actor, file_name, entries, action=action)

    def mutate_batch(self, actor: ActorScope, *, target: str, operations: list[dict[str, Any]]) -> MemorySnapshot:
        """Apply multiple add/patch/replace/remove ops atomically inside a single SQLite transaction."""
        file_name = self._normalize_target(target)
        if not operations:
            raise ValueError("Batch requires at least one operation.")
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            entries = self._load_entries(conn, actor.owner_key, file_name)
            for op in operations:
                act = str(op.get("action", "")).strip()
                content = str(op.get("content", "")).strip()
                old_text = str(op.get("old_text", "")).strip()
                if act in {"add", "patch", "replace"}:
                    if not content:
                        raise ValueError(f"Batch op {act!r} requires non-empty content.")
                    threat = scan_memory_security(content)
                    if threat:
                        raise PermissionError(threat)
                if act == "add":
                    if not any(e.content.strip() == content for e in entries):
                        entries.append(MemoryEntry(entry_id=f"mem_{uuid.uuid4().hex[:10]}", content=content, updated_at=now))
                elif act == "patch":
                    idx = self._find_unique_match(entries, old_text)
                    entries[idx] = MemoryEntry(
                        entry_id=entries[idx].entry_id,
                        content=entries[idx].content.replace(old_text, content, 1),
                        updated_at=now,
                    )
                elif act == "replace":
                    idx = self._find_unique_match(entries, old_text)
                    entries[idx] = MemoryEntry(entry_id=entries[idx].entry_id, content=content, updated_at=now)
                elif act == "remove":
                    idx = self._find_unique_match(entries, old_text)
                    entries.pop(idx)
                else:
                    raise ValueError(f"Unsupported batch action {act!r}.")
            return self._commit_entries(conn, actor, file_name, entries, action=f"batch({len(operations)})")

    @staticmethod
    def _find_unique_match(entries: list[MemoryEntry], needle: str) -> int:
        matches = [i for i, e in enumerate(entries) if needle in e.content or needle == e.entry_id]
        if not matches:
            raise KeyError(f"No memory entry matched {needle!r}.")
        if len(matches) > 1:
            raise ValueError(f"Multiple memory entries ({len(matches)}) matched {needle!r}; be more specific.")
        return matches[0]

    def write(self, actor: ActorScope, name: str, content: str, *, mode: str = "replace") -> MemorySnapshot:
        """Backwards-compatible convenience wrapper mapping append/replace onto curated SQLite mutations."""
        if mode == "append":
            return self.mutate(actor, target=name, action="add", content=content)
        return self.mutate(actor, target=name, action="replace", content=content)

    def rollback(self, actor: ActorScope, name: str, version: int) -> MemorySnapshot:
        file_name = self._normalize_target(name)
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT entries_json FROM memory_revisions
                WHERE owner_key = ? AND file_name = ? AND version = ?
                """,
                (actor.owner_key, file_name, version),
            ).fetchone()
            if not row:
                raise FileNotFoundError(f"Memory version v{version} not found for {file_name}")
            raw_entries = json.loads(row["entries_json"])
            entries = [MemoryEntry(**item) for item in raw_entries]
            return self._commit_entries(conn, actor, file_name, entries, action=f"rollback(v{version})")

    def build_frozen_snapshot(self, actor: ActorScope) -> str:
        """Hermes frozen-snapshot block embedded in static system prefix at thread start for KV cache stability."""
        blocks: list[str] = []
        for fname in ("USER.md", "MEMORY.md"):
            snap = self.read(actor, fname)
            header = f"### {fname} — {snap.usage_percent}% ({snap.char_count}/{snap.char_limit} chars, v{snap.version})"
            if snap.content.strip():
                threat = scan_memory_security(snap.content)
                body = "[BLOCKED BY MEMORY SECURITY SCAN]" if threat else snap.content.strip()
                blocks.append(f"{header}\n{body}")
            else:
                blocks.append(f"{header}\n(empty)")
        return "\n\n".join(blocks)

    def build_digest(self, actor: ActorScope, *, max_chars: int = 4000) -> tuple[str, bool]:
        """Return formatted memory digest with capacity headers and whether truncation occurred."""
        rendered = self.build_frozen_snapshot(actor)
        if len(rendered) <= max_chars:
            return rendered, False
        marker = "\n...[memory truncated]"
        return rendered[: max(0, max_chars - len(marker))] + marker, True
