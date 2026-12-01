"""Proactive Scheduler, Cron, Heartbeat & Inbox engine adapted from Hermes `cron/`.

Hardening invariants preserved from `NousResearch/hermes-agent` (`cron/AGENTS.md`):
- Pinned IANA `timezone` owns the full schedule computation path (`ZoneInfo`).
- At-most-once occurrence ledger: `next_run_at` is advanced BEFORE dispatch and
  `(job_id, scheduled_instant)` is recorded in `job_executions` to prevent double-firing.
- Heartbeat quiet sentinel: `schedule_kind == "heartbeat"` suppresses inbox noise when
  the agent replies `HEARTBEAT_OK` (no actionable update), while still recording the tick.
- Zero dependency on `kernel`: executes jobs via an injected async `runner` callback.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import uuid
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from contracts import ActorScope, InboxFeedbackAction, ProactiveInboxItem, ScheduledJob, ScheduleKind

HEARTBEAT_OK_SENTINEL = "HEARTBEAT_OK"
_DURATION_RE = re.compile(r"^\s*(?:every\s+)?(\d+)\s*([smhd])\s*$", re.IGNORECASE)

JobRunner = Callable[[ScheduledJob], Awaitable[dict[str, Any]]]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat()


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse_cron_field(field: str, min_val: int, max_val: int) -> set[int]:
    values: set[int] = set()
    for part in field.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, step_str = part.split("/", 1)
            step = int(step_str)
            if step <= 0:
                raise ValueError(f"Invalid cron step in {field!r}")
        else:
            base = part

        if base == "*":
            start, end = min_val, max_val
        elif "-" in base:
            s_str, e_str = base.split("-", 1)
            start, end = int(s_str), int(e_str)
        else:
            val = int(base)
            start, end = val, val

        if start < min_val or end > max_val or start > end:
            raise ValueError(f"Cron value out of range [{min_val}..{max_val}] in {field!r}")
        for v in range(start, end + 1, step):
            values.add(v)
    if not values:
        raise ValueError(f"Empty cron field {field!r}")
    return values


def compute_next_run(
    schedule_kind: ScheduleKind,
    schedule_expr: str,
    *,
    tz_name: str = "UTC",
    after: datetime | None = None,
) -> datetime | None:
    """Compute next UTC run instant strictly respecting the job's pinned IANA timezone."""
    now_utc = (after or _utc_now()).astimezone(timezone.utc)
    try:
        tz = ZoneInfo(tz_name or "UTC")
    except Exception as exc:
        raise ValueError(f"Invalid IANA timezone {tz_name!r}: {exc}") from exc

    expr = schedule_expr.strip()
    if schedule_kind in {"interval", "heartbeat"}:
        m = _DURATION_RE.match(expr)
        if not m:
            raise ValueError(
                f"Invalid {schedule_kind} expression {expr!r}; expected e.g. '30s', '15m', '2h', '1d'."
            )
        amount = int(m.group(1))
        unit = m.group(2).lower()
        if amount <= 0:
            raise ValueError("Interval duration must be > 0.")
        delta = {
            "s": timedelta(seconds=amount),
            "m": timedelta(minutes=amount),
            "h": timedelta(hours=amount),
            "d": timedelta(days=amount),
        }[unit]
        return now_utc + delta

    if schedule_kind == "once":
        dt = datetime.fromisoformat(expr.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz)
        return dt.astimezone(timezone.utc)

    # Standard 5-field cron: minute hour day-of-month month day-of-week (0=Sun..6=Sat or 7=Sun)
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"Invalid 5-field cron expression {expr!r}; expected 'MIN HOUR DOM MON DOW'.")
    mins = _parse_cron_field(parts[0], 0, 59)
    hours = _parse_cron_field(parts[1], 0, 23)
    doms = _parse_cron_field(parts[2], 1, 31)
    months = _parse_cron_field(parts[3], 1, 12)
    raw_dows = _parse_cron_field(parts[4], 0, 7)
    dows = {0 if d == 7 else d for d in raw_dows}

    # Search forward minute-by-minute in pinned local timezone (bounded to 366 days).
    cursor = now_utc.astimezone(tz).replace(second=0, microsecond=0) + timedelta(minutes=1)
    limit = cursor + timedelta(days=366)
    while cursor <= limit:
        if cursor.month not in months:
            # Jump to 1st of next month
            next_year = cursor.year + (1 if cursor.month == 12 else 0)
            next_month = 1 if cursor.month == 12 else cursor.month + 1
            cursor = cursor.replace(year=next_year, month=next_month, day=1, hour=0, minute=0)
            continue
        # Convert Python weekday (Mon=0..Sun=6) to cron DOW (Sun=0..Sat=6)
        cron_dow = (cursor.weekday() + 1) % 7
        if cursor.day not in doms or cron_dow not in dows:
            cursor = (cursor + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if cursor.hour not in hours:
            cursor = (cursor + timedelta(hours=1)).replace(minute=0)
            continue
        if cursor.minute in mins:
            return cursor.astimezone(timezone.utc)
        cursor += timedelta(minutes=1)
    return None


class ScheduleStore:
    """SQLite persistence for scheduled jobs, at-most-once execution ledger, and proactive inbox."""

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
                CREATE TABLE IF NOT EXISTS scheduled_jobs (
                    job_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    schedule_kind TEXT NOT NULL,
                    schedule_expr TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    timezone TEXT NOT NULL DEFAULT 'UTC',
                    thread_id TEXT,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    next_run_at TEXT,
                    last_run_at TEXT,
                    last_status TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT '',
                    run_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_due ON scheduled_jobs(enabled, next_run_at);
                CREATE INDEX IF NOT EXISTS idx_jobs_owner ON scheduled_jobs(owner_key, created_at DESC);

                CREATE TABLE IF NOT EXISTS job_executions (
                    exec_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    owner_key TEXT NOT NULL,
                    scheduled_instant TEXT NOT NULL,
                    status TEXT NOT NULL,
                    turn_id TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(job_id, scheduled_instant)
                );

                CREATE TABLE IF NOT EXISTS proactive_inbox (
                    item_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    job_name TEXT NOT NULL,
                    thread_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    cards_json TEXT NOT NULL DEFAULT '[]',
                    topic_tag TEXT NOT NULL DEFAULT 'general',
                    read INTEGER NOT NULL DEFAULT 0,
                    feedback_action TEXT,
                    feedback_note TEXT NOT NULL DEFAULT '',
                    feedback_at TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_inbox_owner ON proactive_inbox(owner_key, created_at DESC);
                """
            )
            existing_cols = {
                r["name"] for r in conn.execute("PRAGMA table_info(proactive_inbox)").fetchall()
            }
            for col_name, col_ddl in (
                ("topic_tag", "TEXT NOT NULL DEFAULT 'general'"),
                ("feedback_action", "TEXT"),
                ("feedback_note", "TEXT NOT NULL DEFAULT ''"),
                ("feedback_at", "TEXT"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE proactive_inbox ADD COLUMN {col_name} {col_ddl}")

    def _row_to_job(self, r: sqlite3.Row) -> ScheduledJob:
        return ScheduledJob(
            job_id=r["job_id"],
            owner_key=r["owner_key"],
            tenant_id=r["tenant_id"],
            user_id=r["user_id"],
            name=r["name"],
            schedule_kind=r["schedule_kind"],
            schedule_expr=r["schedule_expr"],
            prompt=r["prompt"],
            timezone=r["timezone"],
            thread_id=r["thread_id"],
            enabled=bool(r["enabled"]),
            next_run_at=_parse_iso(r["next_run_at"]),
            last_run_at=_parse_iso(r["last_run_at"]),
            last_status=r["last_status"],
            last_error=r["last_error"],
            run_count=int(r["run_count"]),
            created_at=_parse_iso(r["created_at"]) or _utc_now(),
            updated_at=_parse_iso(r["updated_at"]) or _utc_now(),
        )

    def create_job(
        self,
        actor: ActorScope,
        *,
        name: str,
        schedule_kind: ScheduleKind,
        schedule_expr: str,
        prompt: str,
        timezone_name: str = "UTC",
        thread_id: str | None = None,
        now: datetime | None = None,
    ) -> ScheduledJob:
        now_dt = now or _utc_now()
        next_run = compute_next_run(schedule_kind, schedule_expr, tz_name=timezone_name, after=now_dt)
        job = ScheduledJob(
            job_id=f"job_{uuid.uuid4().hex[:12]}",
            owner_key=actor.owner_key,
            tenant_id=actor.tenant_id,
            user_id=actor.user_id,
            name=name.strip(),
            schedule_kind=schedule_kind,
            schedule_expr=schedule_expr.strip(),
            prompt=prompt.strip(),
            timezone=timezone_name or "UTC",
            thread_id=thread_id,
            enabled=True,
            next_run_at=next_run,
            created_at=now_dt,
            updated_at=now_dt,
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scheduled_jobs (
                    job_id, owner_key, tenant_id, user_id, name, schedule_kind, schedule_expr,
                    prompt, timezone, thread_id, enabled, next_run_at, last_run_at,
                    last_status, last_error, run_count, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job.job_id,
                    job.owner_key,
                    job.tenant_id,
                    job.user_id,
                    job.name,
                    job.schedule_kind,
                    job.schedule_expr,
                    job.prompt,
                    job.timezone,
                    job.thread_id,
                    1,
                    _iso(job.next_run_at),
                    None,
                    "",
                    "",
                    0,
                    _iso(job.created_at),
                    _iso(job.updated_at),
                ),
            )
        return job

    def get_job(self, actor: ActorScope, job_id: str) -> ScheduledJob | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM scheduled_jobs WHERE job_id = ? AND owner_key = ?",
                (job_id, actor.owner_key),
            ).fetchone()
        return self._row_to_job(row) if row else None

    def list_jobs(self, actor: ActorScope) -> list[ScheduledJob]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scheduled_jobs WHERE owner_key = ? ORDER BY created_at DESC",
                (actor.owner_key,),
            ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def set_enabled(self, actor: ActorScope, job_id: str, *, enabled: bool) -> ScheduledJob | None:
        job = self.get_job(actor, job_id)
        if job is None:
            return None
        now_dt = _utc_now()
        next_run = (
            compute_next_run(job.schedule_kind, job.schedule_expr, tz_name=job.timezone, after=now_dt)
            if enabled
            else job.next_run_at
        )
        with self._connect() as conn:
            conn.execute(
                "UPDATE scheduled_jobs SET enabled = ?, next_run_at = ?, updated_at = ? WHERE job_id = ? AND owner_key = ?",
                (1 if enabled else 0, _iso(next_run), _iso(now_dt), job_id, actor.owner_key),
            )
        return self.get_job(actor, job_id)

    def delete_job(self, actor: ActorScope, job_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM scheduled_jobs WHERE job_id = ? AND owner_key = ?",
                (job_id, actor.owner_key),
            )
        return cur.rowcount > 0

    def claim_due_jobs(self, *, now: datetime | None = None) -> list[tuple[ScheduledJob, str]]:
        """Atomically advance `next_run_at` BEFORE dispatch & stamp execution ledger (at-most-once)."""
        now_dt = (now or _utc_now()).astimezone(timezone.utc)
        now_iso = _iso(now_dt)
        claimed: list[tuple[ScheduledJob, str]] = []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM scheduled_jobs
                WHERE enabled = 1 AND next_run_at IS NOT NULL AND next_run_at <= ?
                ORDER BY next_run_at ASC
                """,
                (now_iso,),
            ).fetchall()
            for r in rows:
                job = self._row_to_job(r)
                scheduled_instant = r["next_run_at"] or now_iso
                try:
                    conn.execute(
                        """
                        INSERT INTO job_executions (exec_id, job_id, owner_key, scheduled_instant, status, created_at)
                        VALUES (?, ?, ?, ?, 'running', ?)
                        """,
                        (f"exec_{uuid.uuid4().hex[:12]}", job.job_id, job.owner_key, scheduled_instant, now_iso),
                    )
                except sqlite3.IntegrityError:
                    # Already claimed for this scheduled instant.
                    continue

                if job.schedule_kind == "once":
                    conn.execute(
                        "UPDATE scheduled_jobs SET enabled = 0, next_run_at = NULL, updated_at = ? WHERE job_id = ?",
                        (now_iso, job.job_id),
                    )
                else:
                    next_dt = compute_next_run(job.schedule_kind, job.schedule_expr, tz_name=job.timezone, after=now_dt)
                    conn.execute(
                        "UPDATE scheduled_jobs SET next_run_at = ?, updated_at = ? WHERE job_id = ?",
                        (_iso(next_dt), now_iso, job.job_id),
                    )
                claimed.append((job, scheduled_instant))
        return claimed

    def record_execution_result(
        self,
        *,
        job_id: str,
        scheduled_instant: str,
        status: str,
        turn_id: str = "",
        error: str = "",
    ) -> None:
        now_iso = _iso(_utc_now())
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE job_executions SET status = ?, turn_id = ?, error = ?
                WHERE job_id = ? AND scheduled_instant = ?
                """,
                (status, turn_id, error[:500], job_id, scheduled_instant),
            )
            conn.execute(
                """
                UPDATE scheduled_jobs
                SET last_run_at = ?, last_status = ?, last_error = ?, run_count = run_count + 1, updated_at = ?
                WHERE job_id = ?
                """,
                (now_iso, status, error[:500], now_iso, job_id),
            )

    def add_inbox_item(
        self,
        *,
        owner_key: str,
        job_id: str,
        job_name: str,
        thread_id: str,
        turn_id: str,
        title: str,
        content: str,
        cards: list[dict[str, Any]] | None = None,
        topic_tag: str = "general",
    ) -> ProactiveInboxItem:
        now = _utc_now()
        clean_topic = (topic_tag or "general").strip() or "general"
        item = ProactiveInboxItem(
            item_id=f"inb_{uuid.uuid4().hex[:12]}",
            owner_key=owner_key,
            job_id=job_id,
            job_name=job_name,
            thread_id=thread_id,
            turn_id=turn_id,
            title=title,
            content=content,
            cards=list(cards or []),
            topic_tag=clean_topic,
            read=False,
            created_at=now,
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO proactive_inbox (
                    item_id, owner_key, job_id, job_name, thread_id, turn_id,
                    title, content, cards_json, topic_tag, read, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    item.item_id,
                    item.owner_key,
                    item.job_id,
                    item.job_name,
                    item.thread_id,
                    item.turn_id,
                    item.title,
                    item.content,
                    json.dumps(item.cards, ensure_ascii=False),
                    item.topic_tag,
                    _iso(now),
                ),
            )
        return item

    def _row_to_inbox_item(self, r: sqlite3.Row) -> ProactiveInboxItem:
        return ProactiveInboxItem(
            item_id=r["item_id"],
            owner_key=r["owner_key"],
            job_id=r["job_id"],
            job_name=r["job_name"],
            thread_id=r["thread_id"],
            turn_id=r["turn_id"],
            title=r["title"],
            content=r["content"],
            cards=json.loads(r["cards_json"] or "[]"),
            topic_tag=r["topic_tag"] or "general",
            read=bool(r["read"]),
            feedback_action=r["feedback_action"],
            feedback_note=r["feedback_note"] or "",
            feedback_at=_parse_iso(r["feedback_at"]),
            created_at=_parse_iso(r["created_at"]) or _utc_now(),
        )

    def list_inbox(self, actor: ActorScope, *, unread_only: bool = False, limit: int = 20) -> list[ProactiveInboxItem]:
        clause = " AND read = 0" if unread_only else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM proactive_inbox WHERE owner_key = ?{clause} ORDER BY created_at DESC LIMIT ?",
                (actor.owner_key, limit),
            ).fetchall()
        return [self._row_to_inbox_item(r) for r in rows]

    def mark_inbox_read(self, actor: ActorScope, item_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE proactive_inbox SET read = 1 WHERE item_id = ? AND owner_key = ?",
                (item_id, actor.owner_key),
            )
        return cur.rowcount > 0

    def record_inbox_feedback(
        self,
        actor: ActorScope,
        item_id: str,
        *,
        action: InboxFeedbackAction,
        note: str = "",
    ) -> ProactiveInboxItem | None:
        now = _iso(_utc_now())
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE proactive_inbox
                SET feedback_action = ?, feedback_note = ?, feedback_at = ?, read = 1
                WHERE item_id = ? AND owner_key = ?
                """,
                (action, note[:500], now, item_id, actor.owner_key),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM proactive_inbox WHERE item_id = ? AND owner_key = ?",
                (item_id, actor.owner_key),
            ).fetchone()
        return self._row_to_inbox_item(row) if row is not None else None


class ProactiveScheduler:
    """Async background ticker dispatching due scheduled jobs & heartbeats to an injected runner."""

    def __init__(
        self,
        *,
        store: ScheduleStore,
        runner: JobRunner,
        poll_interval_seconds: float = 15.0,
    ) -> None:
        self.store = store
        self._runner = runner
        self._poll_interval = max(0.2, poll_interval_seconds)
        self._task: asyncio.Task[None] | None = None
        self._stop_event: asyncio.Event | None = None

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="agent-cloud-scheduler")

    async def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except BaseException:
                pass
            self._task = None

    async def _loop(self) -> None:
        assert self._stop_event is not None
        while not self._stop_event.is_set():
            try:
                await self.tick_now()
            except Exception:
                pass
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_interval)
            except TimeoutError:
                continue

    async def tick_now(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        """Claim and execute all due jobs once (at-most-once guarded)."""
        due = self.store.claim_due_jobs(now=now)
        results: list[dict[str, Any]] = []
        for job, scheduled_instant in due:
            res = await self._execute_job(job, scheduled_instant=scheduled_instant)
            results.append(res)
        return results

    async def run_job_now(self, actor: ActorScope, job_id: str) -> dict[str, Any]:
        """Manually execute a single job immediately."""
        job = self.store.get_job(actor, job_id)
        if job is None:
            raise ValueError(f"Scheduled job {job_id!r} not found.")
        manual_instant = f"manual:{_iso(_utc_now())}"
        return await self._execute_job(job, scheduled_instant=manual_instant)

    async def _execute_job(self, job: ScheduledJob, *, scheduled_instant: str) -> dict[str, Any]:
        try:
            outcome = await self._runner(job)
            reply = str(outcome.get("reply", "")).strip()
            thread_id = str(outcome.get("thread_id", job.thread_id or ""))
            turn_id = str(outcome.get("turn_id", ""))
            cards = outcome.get("cards") or []

            # Heartbeat quiet sentinel: suppress inbox delivery when agent says HEARTBEAT_OK.
            suppressed = job.schedule_kind == "heartbeat" and (
                not reply or HEARTBEAT_OK_SENTINEL in reply.upper()
            )
            inbox_item_id: str | None = None
            if not suppressed and (reply or cards):
                item = self.store.add_inbox_item(
                    owner_key=job.owner_key,
                    job_id=job.job_id,
                    job_name=job.name,
                    thread_id=thread_id,
                    turn_id=turn_id,
                    title=job.name,
                    content=reply,
                    cards=cards,
                )
                inbox_item_id = item.item_id

            status = "heartbeat_ok" if suppressed else "completed"
            self.store.record_execution_result(
                job_id=job.job_id,
                scheduled_instant=scheduled_instant,
                status=status,
                turn_id=turn_id,
            )
            return {
                "job_id": job.job_id,
                "name": job.name,
                "status": status,
                "thread_id": thread_id,
                "turn_id": turn_id,
                "inbox_item_id": inbox_item_id,
                "suppressed": suppressed,
            }
        except Exception as exc:
            self.store.record_execution_result(
                job_id=job.job_id,
                scheduled_instant=scheduled_instant,
                status="failed",
                error=str(exc),
            )
            return {
                "job_id": job.job_id,
                "name": job.name,
                "status": "failed",
                "error": str(exc),
            }
