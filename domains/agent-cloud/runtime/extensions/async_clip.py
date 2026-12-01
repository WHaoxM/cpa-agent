"""Runtime extension: async clip/read-later ingestion queue (URL/text -> DocumentService -> Wiki -> Inbox)."""

from __future__ import annotations

import asyncio
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from contracts import ActorScope
from services.files import DocumentService
from services.memory import WikiMemoryService
from services.scheduler import ScheduleStore


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(title: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "-", title.strip().lower()).strip("-")
    return cleaned[:48] or f"clip-{uuid.uuid4().hex[:6]}"


class AsyncClipExtension:
    """Personal Agent runtime extension for zero-friction mobile 'throw-and-forget' clipping.

    Stores clip jobs in its own `runtime_async_clips` table, parses content via L1 `DocumentService`,
    writes a durable note to personal `wiki/clips/<slug>.md`, and delivers a concise summary card
    to `proactive_inbox`.
    """

    def __init__(
        self,
        *,
        db_path: Path,
        documents: DocumentService,
        wiki: WikiMemoryService,
        schedules: ScheduleStore,
    ) -> None:
        self._db_path = db_path
        self._documents = documents
        self._wiki = wiki
        self._schedules = schedules
        self._tasks: set[asyncio.Task[None]] = set()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self._db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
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
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runtime_async_clips (
                    clip_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source_url TEXT NOT NULL DEFAULT '',
                    topic_tag TEXT NOT NULL DEFAULT 'clip',
                    parse_status TEXT NOT NULL DEFAULT 'pending',
                    status TEXT NOT NULL DEFAULT 'queued',
                    wiki_slug TEXT NOT NULL DEFAULT '',
                    inbox_item_id TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def enqueue_clip(
        self,
        actor: ActorScope,
        *,
        title: str,
        raw_text: str,
        source_url: str = "",
        topic_tag: str = "clip",
    ) -> dict[str, Any]:
        """Persist a clip request and schedule non-blocking background digestion."""
        clip_id = f"clip_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        clean_title = title.strip() or "Untitled Clip"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runtime_async_clips
                    (clip_id, owner_key, title, source_url, topic_tag, parse_status, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'pending', 'queued', ?, ?)
                """,
                (clip_id, actor.owner_key, clean_title, source_url.strip(), topic_tag.strip() or "clip", now, now),
            )

        task = asyncio.create_task(
            self._process_clip(
                actor=actor,
                clip_id=clip_id,
                title=clean_title,
                raw_text=raw_text,
                source_url=source_url.strip(),
                topic_tag=topic_tag.strip() or "clip",
            ),
            name=f"async-clip-{clip_id}",
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return self.get_clip(actor, clip_id) or {"clip_id": clip_id, "status": "queued"}

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def _process_clip(
        self,
        *,
        actor: ActorScope,
        clip_id: str,
        title: str,
        raw_text: str,
        source_url: str,
        topic_tag: str,
    ) -> None:
        try:
            doc = self._documents.ingest_text(
                actor,
                filename=f"{_slugify(title)}.txt",
                text=raw_text,
            )
            parse_status = doc.parse_status
            excerpt = raw_text.strip()[:800]
            slug = _slugify(title)
            wiki_body = (
                f"# {title}\n\n"
                f"- Source: {source_url or 'user_clip'}\n"
                f"- Parse Status: {parse_status}\n"
                f"- Document ID: {doc.file_id}\n\n"
                f"## Digested Notes\n\n{excerpt}\n"
            )
            page = self._wiki.write_page(
                actor,
                domain="clips",
                slug=slug,
                title=title,
                content=wiki_body,
            )
            card = {
                "card_type": "clip_digest",
                "title": f"已内化收藏：{title}",
                "summary": excerpt[:220],
                "data": {
                    "conclusion": f"已将《{title}》沉淀到个人 Wiki（clips/{page.slug}）。",
                    "evidence_status": "verified" if parse_status == "complete" else "insufficient",
                    "evidence_refs": [source_url] if source_url else [f"doc:{doc.file_id}"],
                    "wiki_path": f"clips/{page.slug}",
                },
            }
            inbox_item = self._schedules.add_inbox_item(
                owner_key=actor.owner_key,
                job_id=clip_id,
                job_name="async_clip_digest",
                thread_id="",
                turn_id="",
                title=f"收藏已消化：{title}",
                content=excerpt[:360],
                cards=[card],
                topic_tag=topic_tag,
            )
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE runtime_async_clips
                    SET parse_status = ?, status = 'completed', wiki_slug = ?, inbox_item_id = ?, updated_at = ?
                    WHERE clip_id = ?
                    """,
                    (parse_status, f"clips/{page.slug}", inbox_item.item_id, _utc_now_iso(), clip_id),
                )
        except Exception as exc:
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE runtime_async_clips
                    SET status = 'failed', error = ?, updated_at = ?
                    WHERE clip_id = ?
                    """,
                    (str(exc)[:400], _utc_now_iso(), clip_id),
                )

    def get_clip(self, actor: ActorScope, clip_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runtime_async_clips WHERE clip_id = ? AND owner_key = ?",
                (clip_id, actor.owner_key),
            ).fetchone()
        return dict(row) if row else None

    def list_clips(self, actor: ActorScope, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runtime_async_clips WHERE owner_key = ? ORDER BY created_at DESC LIMIT ?",
                (actor.owner_key, limit),
            ).fetchall()
        return [dict(r) for r in rows]
