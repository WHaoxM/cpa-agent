"""Owner-bound read-only private workbench & personal graph store for P0 Mobile MCP."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PrivateWorkbenchStore:
    """Owner-scoped read-only projection store (SQLite local/test backend; replaceable by MySQL/Neo4j adapter).

    Hard invariant: every read strictly filters by server-bound `owner_key`.
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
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
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS cpa_workbench_profiles (
                    owner_key TEXT PRIMARY KEY,
                    profile_version TEXT NOT NULL,
                    school_name TEXT NOT NULL DEFAULT '',
                    degree TEXT NOT NULL DEFAULT '',
                    major TEXT NOT NULL DEFAULT '',
                    stage TEXT NOT NULL DEFAULT 'unknown',
                    target_direction TEXT NOT NULL DEFAULT '',
                    self_described_tags_json TEXT NOT NULL DEFAULT '[]',
                    confirmed_skills_json TEXT NOT NULL DEFAULT '[]',
                    resume_summary TEXT NOT NULL DEFAULT '',
                    d1_status TEXT NOT NULL DEFAULT 'partial',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS cpa_personal_graph_entities (
                    owner_key TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    name TEXT NOT NULL,
                    aligned_skill_id TEXT NOT NULL DEFAULT '',
                    evidence_source TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (owner_key, entity_id)
                );
                """
            )

    def seed_owner_profile(
        self,
        *,
        owner_key: str,
        profile_version: str = "v1",
        school_name: str = "",
        degree: str = "",
        major: str = "",
        stage: str = "junior",
        target_direction: str = "",
        self_described_tags: list[str] | None = None,
        confirmed_skills: list[str] | None = None,
        resume_summary: str = "",
        d1_status: str = "partial",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cpa_workbench_profiles (
                    owner_key, profile_version, school_name, degree, major, stage,
                    target_direction, self_described_tags_json, confirmed_skills_json,
                    resume_summary, d1_status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_key) DO UPDATE SET
                    profile_version = excluded.profile_version,
                    school_name = excluded.school_name,
                    degree = excluded.degree,
                    major = excluded.major,
                    stage = excluded.stage,
                    target_direction = excluded.target_direction,
                    self_described_tags_json = excluded.self_described_tags_json,
                    confirmed_skills_json = excluded.confirmed_skills_json,
                    resume_summary = excluded.resume_summary,
                    d1_status = excluded.d1_status,
                    updated_at = excluded.updated_at
                """,
                (
                    owner_key,
                    profile_version,
                    school_name,
                    degree,
                    major,
                    stage,
                    target_direction,
                    json.dumps(self_described_tags or [], ensure_ascii=False),
                    json.dumps(confirmed_skills or [], ensure_ascii=False),
                    resume_summary,
                    d1_status,
                    _utc_now_iso(),
                ),
            )

    def seed_personal_graph_entity(
        self,
        *,
        owner_key: str,
        entity_id: str,
        entity_type: str,
        name: str,
        aligned_skill_id: str = "",
        evidence_source: str = "confirmed_resume",
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cpa_personal_graph_entities
                    (owner_key, entity_id, entity_type, name, aligned_skill_id, evidence_source)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(owner_key, entity_id) DO UPDATE SET
                    name = excluded.name,
                    aligned_skill_id = excluded.aligned_skill_id,
                    evidence_source = excluded.evidence_source
                """,
                (owner_key, entity_id, entity_type, name, aligned_skill_id, evidence_source),
            )

    def get_workbench_profile(self, owner_key: str, *, include_resume_summary: bool = True) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM cpa_workbench_profiles WHERE owner_key = ?",
                (owner_key,),
            ).fetchone()
        if row is None:
            return {
                "found": False,
                "owner_bound": True,
                "evidence_status": "insufficient",
                "profile": None,
                "message": "当前账号尚未建立已确认的个人职业档案。",
            }
        profile = {
            "profile_version": row["profile_version"],
            "school_name": row["school_name"],
            "degree": row["degree"],
            "major": row["major"],
            "stage": row["stage"],
            "target_direction": row["target_direction"],
            "self_described_tags": json.loads(row["self_described_tags_json"] or "[]"),
            "confirmed_skills": json.loads(row["confirmed_skills_json"] or "[]"),
            "d1_status": row["d1_status"],
            "updated_at": row["updated_at"],
        }
        if include_resume_summary:
            profile["resume_summary"] = row["resume_summary"]
        return {
            "found": True,
            "owner_bound": True,
            "evidence_status": "verified",
            "profile": profile,
        }

    def query_personal_graph(self, owner_key: str, *, target_role_id: str = "") -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cpa_personal_graph_entities WHERE owner_key = ? ORDER BY entity_id",
                (owner_key,),
            ).fetchall()
        entities = [
            {
                "entity_id": r["entity_id"],
                "entity_type": r["entity_type"],
                "name": r["name"],
                "aligned_skill_id": r["aligned_skill_id"],
                "evidence_source": r["evidence_source"],
            }
            for r in rows
        ]
        aligned_skills = sorted({e["aligned_skill_id"] for e in entities if e["aligned_skill_id"]})
        return {
            "subgraph": "personal_private_4",
            "owner_bound": True,
            "target_role_id": target_role_id or None,
            "entity_count": len(entities),
            "aligned_skill_ids": aligned_skills,
            "entities": entities,
        }
