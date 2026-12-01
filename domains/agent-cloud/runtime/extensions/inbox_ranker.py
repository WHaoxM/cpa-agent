"""Runtime extension: feedback-driven Today inbox card ranker with 14-day topic cooldown."""

from __future__ import annotations

import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from contracts import ActorScope, InboxFeedbackAction, ProactiveInboxItem
from services.scheduler import ScheduleStore


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat() if dt else None


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class InboxRankerExtension:
    """Personal Agent runtime extension managing topic weights, depth level, and Top-N Today ranking.

    Owns its own `runtime_inbox_topic_weights` SQLite table so L0-L2 microkernel stays untouched.
    """

    def __init__(self, *, db_path: Path, schedules: ScheduleStore, default_daily_cap: int = 3) -> None:
        self._db_path = db_path
        self._schedules = schedules
        self._default_daily_cap = max(1, default_daily_cap)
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
                CREATE TABLE IF NOT EXISTS runtime_inbox_topic_weights (
                    owner_key TEXT NOT NULL,
                    topic_tag TEXT NOT NULL,
                    weight REAL NOT NULL DEFAULT 1.0,
                    depth_level INTEGER NOT NULL DEFAULT 1,
                    muted_until TEXT,
                    bandit_alpha REAL NOT NULL DEFAULT 2.0,
                    bandit_beta REAL NOT NULL DEFAULT 2.0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (owner_key, topic_tag)
                )
                """
            )
            cols = {r[1] for r in conn.execute("PRAGMA table_info(runtime_inbox_topic_weights)").fetchall()}
            if "bandit_alpha" not in cols:
                conn.execute("ALTER TABLE runtime_inbox_topic_weights ADD COLUMN bandit_alpha REAL NOT NULL DEFAULT 2.0")
            if "bandit_beta" not in cols:
                conn.execute("ALTER TABLE runtime_inbox_topic_weights ADD COLUMN bandit_beta REAL NOT NULL DEFAULT 2.0")

    def apply_feedback(
        self,
        actor: ActorScope,
        *,
        item_id: str,
        action: InboxFeedbackAction,
        note: str = "",
    ) -> dict[str, Any] | None:
        """Record feedback in ScheduleStore and update runtime topic weight / Beta-Bandit / depth / mute state."""
        updated = self._schedules.record_inbox_feedback(actor, item_id, action=action, note=note)
        if updated is None:
            return None

        now = _utc_now()
        topic = (updated.topic_tag or "general").strip().lower()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runtime_inbox_topic_weights WHERE owner_key = ? AND topic_tag = ?",
                (actor.owner_key, topic),
            ).fetchone()
            weight = float(row["weight"]) if row else 1.0
            depth = int(row["depth_level"]) if row else 1
            muted_until = _parse_iso(row["muted_until"]) if row else None
            b_alpha = float(row["bandit_alpha"]) if row else 2.0
            b_beta = float(row["bandit_beta"]) if row else 2.0

            if action == "useful":
                weight = min(3.0, round(weight + 0.2, 3))
                b_alpha += 1.0
                muted_until = None
            elif action == "too_shallow":
                depth = min(5, depth + 1)
                weight = min(3.0, round(weight + 0.1, 3))
                b_alpha += 0.5
            elif action == "dismiss":
                weight = max(0.2, round(weight - 0.25, 3))
                b_beta += 1.0
            elif action == "mute":
                weight = max(0.1, round(weight - 0.5, 3))
                b_beta += 2.0
                muted_until = now + timedelta(days=14)

            conn.execute(
                """
                INSERT INTO runtime_inbox_topic_weights
                    (owner_key, topic_tag, weight, depth_level, muted_until, bandit_alpha, bandit_beta, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_key, topic_tag) DO UPDATE SET
                    weight = excluded.weight,
                    depth_level = excluded.depth_level,
                    muted_until = excluded.muted_until,
                    bandit_alpha = excluded.bandit_alpha,
                    bandit_beta = excluded.bandit_beta,
                    updated_at = excluded.updated_at
                """,
                (actor.owner_key, topic, weight, depth, _iso(muted_until), b_alpha, b_beta, _iso(now)),
            )

        return {
            "item": updated.model_dump(mode="json"),
            "topic_preference": {
                "topic_tag": topic,
                "weight": weight,
                "depth_level": depth,
                "muted_until": _iso(muted_until),
                "bandit_mean": round(b_alpha / (b_alpha + b_beta), 4),
            },
        }

    def get_topic_preferences(self, actor: ActorScope) -> dict[str, dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runtime_inbox_topic_weights WHERE owner_key = ?",
                (actor.owner_key,),
            ).fetchall()
        return {
            r["topic_tag"]: {
                "weight": float(r["weight"]),
                "depth_level": int(r["depth_level"]),
                "muted_until": r["muted_until"],
                "bandit_alpha": float(r["bandit_alpha"]),
                "bandit_beta": float(r["bandit_beta"]),
            }
            for r in rows
        }

    def rank_today_inbox(
        self,
        actor: ActorScope,
        *,
        limit: int | None = None,
        unread_only: bool = True,
        now: datetime | None = None,
        mmr_lambda: float = 0.72,
    ) -> list[dict[str, Any]]:
        """Beta-Bernoulli Bandit + MMR diverse Today card ranking with mute filtering and daily Top-N cap."""
        ref_now = now or _utc_now()
        cap = limit or self._default_daily_cap
        items: list[ProactiveInboxItem] = self._schedules.list_inbox(
            actor, unread_only=unread_only, limit=max(cap * 5, 30)
        )
        prefs = self.get_topic_preferences(actor)

        candidates: list[tuple[float, dict[str, Any]]] = []
        for item in items:
            topic = (item.topic_tag or "general").strip().lower()
            pref = prefs.get(topic) or {
                "weight": 1.0,
                "depth_level": 1,
                "muted_until": None,
                "bandit_alpha": 2.0,
                "bandit_beta": 2.0,
            }
            muted_until = _parse_iso(pref["muted_until"])
            if muted_until is not None and muted_until > ref_now:
                continue

            age_hours = max(0.0, (ref_now - item.created_at).total_seconds() / 3600.0)
            freshness = math.pow(0.5, age_hours / 36.0)
            urgency = 1.2 if any(k in item.title.lower() for k in ("deadline", "截止", "面试", "秋招", "alert")) else 1.0
            a = float(pref.get("bandit_alpha", 2.0))
            b = float(pref.get("bandit_beta", 2.0))
            bandit_mean = a / (a + b)
            ucb_bonus = min(0.25, math.sqrt(0.5 / max(1.0, a + b)))
            pref_signal = 0.5 * float(pref["weight"]) + 1.0 * (bandit_mean + ucb_bonus)

            score = round(0.40 * urgency + 0.35 * pref_signal + 0.25 * freshness, 4)
            dumped = {
                "rank_score": score,
                "depth_level": int(pref["depth_level"]),
                **item.model_dump(mode="json"),
            }
            candidates.append((score, dumped))

        candidates.sort(key=lambda t: t[0], reverse=True)
        selected: list[dict[str, Any]] = []
        selected_topics: list[str] = []
        pool = list(candidates)
        while pool and len(selected) < cap:
            best_idx = 0
            best_mmr = float("-inf")
            for idx, (rel_score, entry) in enumerate(pool):
                t = str(entry.get("topic_tag") or "general").strip().lower()
                max_sim = 1.0 if t in selected_topics else 0.0
                mmr = mmr_lambda * rel_score - (1.0 - mmr_lambda) * max_sim
                if mmr > best_mmr:
                    best_mmr = mmr
                    best_idx = idx
            _, chosen = pool.pop(best_idx)
            selected.append(chosen)
            selected_topics.append(str(chosen.get("topic_tag") or "general").strip().lower())
        return selected
