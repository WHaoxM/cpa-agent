"""Dynamic collection target & data-gap feedback queue store."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Literal

from contracts.source import CollectionTarget
from storage.database import IntelDatabase


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TargetStore:
    """Stores demand-driven data gaps & candidate spikes so collectors prioritize what users actually ask for."""

    def __init__(self, db: IntelDatabase) -> None:
        self.db = db

    def record_target(
        self,
        *,
        target_type: Literal["job", "project", "sentiment", "taxonomy"],
        query_term: str,
        region_hint: str = "",
        reason: Literal["data_gap", "taxonomy", "candidate_spike"] = "data_gap",
        priority_boost: int = 2,
    ) -> CollectionTarget | None:
        clean_term = query_term.strip()
        if not clean_term:
            return None
        clean_region = region_hint.strip()
        key = f"{target_type}|{clean_term.lower()}|{clean_region.lower()}"
        target_id = "tgt_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
        now = _now_iso()

        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM intel_collection_targets WHERE target_id = ?",
                (target_id,),
            ).fetchone()
            if row is None:
                conn.execute(
                    """
                    INSERT INTO intel_collection_targets
                        (target_id, target_type, query_term, region_hint, reason, priority, hit_count, status, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, 'pending', ?)
                    """,
                    (target_id, target_type, clean_term, clean_region, reason, priority_boost, now),
                )
                return CollectionTarget(
                    target_id=target_id,
                    target_type=target_type,
                    query_term=clean_term,
                    region_hint=clean_region,
                    reason=reason,
                    priority=priority_boost,
                    hit_count=1,
                    status="pending",
                )

            new_hits = int(row["hit_count"]) + 1
            new_priority = min(100, int(row["priority"]) + priority_boost)
            conn.execute(
                """
                UPDATE intel_collection_targets
                SET priority = ?, hit_count = ?, status = 'pending', reason = ?, updated_at = ?
                WHERE target_id = ?
                """,
                (new_priority, new_hits, reason, now, target_id),
            )
            return CollectionTarget(
                target_id=target_id,
                target_type=target_type,
                query_term=clean_term,
                region_hint=clean_region,
                reason=reason,
                priority=new_priority,
                hit_count=new_hits,
                status="pending",
            )

    def list_pending(
        self,
        *,
        target_type: Literal["job", "project", "sentiment", "taxonomy"] | None = None,
        limit: int = 10,
    ) -> list[CollectionTarget]:
        if target_type is not None:
            sql = """
                SELECT * FROM intel_collection_targets
                WHERE target_type = ? AND status = 'pending'
                ORDER BY priority DESC, hit_count DESC, updated_at DESC
                LIMIT ?
            """
            params = (target_type, limit)
        else:
            sql = """
                SELECT * FROM intel_collection_targets
                WHERE status = 'pending'
                ORDER BY priority DESC, hit_count DESC, updated_at DESC
                LIMIT ?
            """
            params = (limit,)
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            CollectionTarget(
                target_id=r["target_id"],
                target_type=r["target_type"],
                query_term=r["query_term"],
                region_hint=r["region_hint"],
                reason=r["reason"],
                priority=int(r["priority"]),
                hit_count=int(r["hit_count"]),
                status=r["status"],
                updated_at=datetime.fromisoformat(r["updated_at"]),
            )
            for r in rows
        ]

    def mark_fulfilled(self, target_ids: list[str]) -> int:
        if not target_ids:
            return 0
        now = _now_iso()
        placeholders = ",".join("?" for _ in target_ids)
        with self.db.connect() as conn:
            cur = conn.execute(
                f"UPDATE intel_collection_targets SET status = 'fulfilled', updated_at = ? WHERE target_id IN ({placeholders})",
                [now, *target_ids],
            )
            return int(cur.rowcount)

    def pending_count(self) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS c FROM intel_collection_targets WHERE status = 'pending'"
            ).fetchone()
            return int(row["c"]) if row else 0
