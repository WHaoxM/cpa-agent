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

                CREATE TABLE IF NOT EXISTS cpa_learning_mock_records (
                    record_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    record_type TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    weaknesses_json TEXT NOT NULL DEFAULT '[]',
                    next_actions_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cpa_learning_owner ON cpa_learning_mock_records(owner_key, created_at DESC);

                CREATE TABLE IF NOT EXISTS cpa_application_funnel_logs (
                    log_id TEXT PRIMARY KEY,
                    owner_key TEXT NOT NULL,
                    company TEXT NOT NULL DEFAULT '',
                    role_family TEXT NOT NULL DEFAULT '',
                    region TEXT NOT NULL DEFAULT '',
                    stage_reached TEXT NOT NULL DEFAULT 'applied',
                    hard_gate_flags_json TEXT NOT NULL DEFAULT '[]',
                    resume_version_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_cpa_funnel_owner ON cpa_application_funnel_logs(owner_key, created_at DESC);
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

    def record_learning_or_mock(
        self,
        *,
        owner_key: str,
        record_type: str,
        topic: str,
        summary: str,
        weaknesses: list[str] | None = None,
        next_actions: list[str] | None = None,
    ) -> dict[str, Any]:
        import uuid

        clean_type = record_type.strip().lower()
        if clean_type not in {"project", "mock_interview", "reflection"}:
            clean_type = "mock_interview"
        rec_id = f"lrn_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        clean_weak = [w.strip() for w in (weaknesses or []) if w.strip()]
        clean_next = [a.strip() for a in (next_actions or []) if a.strip()]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cpa_learning_mock_records
                    (record_id, owner_key, record_type, topic, summary, weaknesses_json, next_actions_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec_id,
                    owner_key,
                    clean_type,
                    topic.strip() or "Untitled Session",
                    summary.strip(),
                    json.dumps(clean_weak, ensure_ascii=False),
                    json.dumps(clean_next, ensure_ascii=False),
                    now,
                ),
            )
        return {
            "record_id": rec_id,
            "owner_bound": True,
            "record_type": clean_type,
            "topic": topic.strip() or "Untitled Session",
            "summary": summary.strip(),
            "weaknesses": clean_weak,
            "next_actions": clean_next,
            "created_at": now,
        }

    def list_learning_or_mock(self, owner_key: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cpa_learning_mock_records WHERE owner_key = ? ORDER BY created_at DESC LIMIT ?",
                (owner_key, limit),
            ).fetchall()
        return [
            {
                "record_id": r["record_id"],
                "record_type": r["record_type"],
                "topic": r["topic"],
                "summary": r["summary"],
                "weaknesses": json.loads(r["weaknesses_json"] or "[]"),
                "next_actions": json.loads(r["next_actions_json"] or "[]"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def log_application_funnel(
        self,
        *,
        owner_key: str,
        company: str = "",
        role_family: str = "",
        region: str = "",
        stage_reached: str = "applied",
        hard_gate_flags: list[str] | None = None,
        resume_version_id: str = "",
    ) -> dict[str, Any]:
        import uuid

        clean_stage = stage_reached.strip().lower()
        if clean_stage not in {"applied", "no_reply", "screen_rejected", "interview_1", "interview_2", "offer"}:
            clean_stage = "applied"
        log_id = f"fnl_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        clean_flags = [f.strip() for f in (hard_gate_flags or []) if f.strip()]
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cpa_application_funnel_logs
                    (log_id, owner_key, company, role_family, region, stage_reached,
                     hard_gate_flags_json, resume_version_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    owner_key,
                    company.strip(),
                    role_family.strip(),
                    region.strip(),
                    clean_stage,
                    json.dumps(clean_flags, ensure_ascii=False),
                    resume_version_id.strip(),
                    now,
                ),
            )
        return {
            "log_id": log_id,
            "owner_bound": True,
            "company": company.strip(),
            "role_family": role_family.strip(),
            "region": region.strip(),
            "stage_reached": clean_stage,
            "hard_gate_flags": clean_flags,
            "resume_version_id": resume_version_id.strip(),
            "created_at": now,
        }

    def list_application_funnel(self, owner_key: str, *, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM cpa_application_funnel_logs WHERE owner_key = ? ORDER BY created_at DESC LIMIT ?",
                (owner_key, limit),
            ).fetchall()
        return [
            {
                "log_id": r["log_id"],
                "company": r["company"],
                "role_family": r["role_family"],
                "region": r["region"],
                "stage_reached": r["stage_reached"],
                "hard_gate_flags": json.loads(r["hard_gate_flags_json"] or "[]"),
                "resume_version_id": r["resume_version_id"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
