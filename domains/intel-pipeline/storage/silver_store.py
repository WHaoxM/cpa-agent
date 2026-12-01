"""Silver layer store — structured jobs (with 60d expiry), market signals, and learning projects."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from contracts.facts import JobPosting, LearningProject, MarketSignal
from storage.database import IntelDatabase


class SilverStore:
    def __init__(self, db: IntelDatabase) -> None:
        self.db = db

    def upsert_job(self, job: JobPosting) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO intel_job_postings (
                    job_id, doc_id, title, company, role_family_id, role_family_name,
                    region_id, region_name, salary_min_k, salary_max_k, salary_currency,
                    experience_level, stage_tags_json, skill_ids_json, skill_names_json, raw_skills_json,
                    summary, source_name, source_url, extractor,
                    published_at, last_seen_at, expires_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    title = excluded.title,
                    role_family_id = excluded.role_family_id,
                    role_family_name = excluded.role_family_name,
                    region_id = excluded.region_id,
                    region_name = excluded.region_name,
                    salary_min_k = COALESCE(excluded.salary_min_k, intel_job_postings.salary_min_k),
                    salary_max_k = COALESCE(excluded.salary_max_k, intel_job_postings.salary_max_k),
                    stage_tags_json = excluded.stage_tags_json,
                    skill_ids_json = excluded.skill_ids_json,
                    skill_names_json = excluded.skill_names_json,
                    raw_skills_json = excluded.raw_skills_json,
                    summary = excluded.summary,
                    last_seen_at = excluded.last_seen_at,
                    expires_at = excluded.expires_at,
                    status = excluded.status
                """,
                (
                    job.job_id,
                    job.doc_id,
                    job.title,
                    job.company,
                    job.role_family_id,
                    job.role_family_name,
                    job.region_id,
                    job.region_name,
                    job.salary_min_k,
                    job.salary_max_k,
                    job.salary_currency,
                    job.experience_level,
                    json.dumps(job.stage_tags, ensure_ascii=False),
                    json.dumps(job.skill_ids, ensure_ascii=False),
                    json.dumps(job.skill_names, ensure_ascii=False),
                    json.dumps(job.raw_skills, ensure_ascii=False),
                    job.summary,
                    job.source_name,
                    job.source_url,
                    job.extractor,
                    job.published_at.isoformat(),
                    job.last_seen_at.isoformat(),
                    job.expires_at.isoformat(),
                    job.status,
                ),
            )

    def expire_stale_jobs(self, *, now: datetime | None = None) -> int:
        cutoff = (now or datetime.now(timezone.utc)).isoformat()
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE intel_job_postings SET status = 'expired' WHERE status = 'active' AND expires_at < ?",
                (cutoff,),
            )
            return int(cur.rowcount)

    def search_jobs(
        self,
        *,
        region_id: str | None = None,
        role_family_id: str | None = None,
        skill_id: str | None = None,
        stage: str | None = None,
        keyword: str | None = None,
        only_active: bool = True,
        limit: int = 20,
    ) -> list[JobPosting]:
        clauses: list[str] = []
        params: list[Any] = []
        if only_active:
            clauses.append("status = 'active'")
        if region_id and region_id != "reg_national":
            clauses.append("region_id = ?")
            params.append(region_id)
        if role_family_id:
            clauses.append("role_family_id = ?")
            params.append(role_family_id)
        if skill_id:
            clauses.append("skill_ids_json LIKE ?")
            params.append(f'%"{skill_id}"%')
        if stage:
            clauses.append("stage_tags_json LIKE ?")
            params.append(f'%"{stage.strip().lower()}"%')
        if keyword:
            clauses.append("(title LIKE ? OR company LIKE ? OR summary LIKE ? OR skill_names_json LIKE ?)")
            like = f"%{keyword}%"
            params.extend([like, like, like, like])

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM intel_job_postings {where} ORDER BY published_at DESC LIMIT ?"
        params.append(limit)
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_job(r) for r in rows]

    def list_jobs_in_window(
        self,
        *,
        days: int = 90,
        now: datetime | None = None,
        include_expired: bool = False,
    ) -> list[JobPosting]:
        since = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat()
        status_clause = "" if include_expired else "AND status = 'active'"
        with self.db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM intel_job_postings WHERE published_at >= ? {status_clause} ORDER BY published_at DESC",
                (since,),
            ).fetchall()
        return [self._row_to_job(r) for r in rows]

    def _row_to_job(self, r: Any) -> JobPosting:
        return JobPosting(
            job_id=r["job_id"],
            doc_id=r["doc_id"],
            title=r["title"],
            company=r["company"],
            role_family_id=r["role_family_id"],
            role_family_name=r["role_family_name"],
            region_id=r["region_id"],
            region_name=r["region_name"],
            salary_min_k=r["salary_min_k"],
            salary_max_k=r["salary_max_k"],
            salary_currency=r["salary_currency"],
            experience_level=r["experience_level"],
            stage_tags=json.loads(r["stage_tags_json"] or "[]"),
            skill_ids=json.loads(r["skill_ids_json"] or "[]"),
            skill_names=json.loads(r["skill_names_json"] or "[]"),
            raw_skills=json.loads(r["raw_skills_json"] or "[]"),
            summary=r["summary"],
            source_name=r["source_name"],
            source_url=r["source_url"],
            extractor=r["extractor"],
            published_at=datetime.fromisoformat(r["published_at"]),
            last_seen_at=datetime.fromisoformat(r["last_seen_at"]),
            expires_at=datetime.fromisoformat(r["expires_at"]),
            status=r["status"],
        )

    def upsert_signal(self, signal: MarketSignal) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO intel_market_signals (
                    signal_id, doc_id, region_id, region_name, role_family_id,
                    topic, sentiment, summary, skill_ids_json, confidence,
                    source_name, source_url, extractor, published_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(signal_id) DO UPDATE SET
                    sentiment = excluded.sentiment,
                    summary = excluded.summary,
                    skill_ids_json = excluded.skill_ids_json,
                    confidence = excluded.confidence
                """,
                (
                    signal.signal_id,
                    signal.doc_id,
                    signal.region_id,
                    signal.region_name,
                    signal.role_family_id,
                    signal.topic,
                    signal.sentiment,
                    signal.summary,
                    json.dumps(signal.skill_ids, ensure_ascii=False),
                    signal.confidence,
                    signal.source_name,
                    signal.source_url,
                    signal.extractor,
                    signal.published_at.isoformat(),
                ),
            )

    def list_signals(
        self,
        *,
        region_id: str | None = None,
        role_family_id: str | None = None,
        days: int = 90,
        limit: int = 50,
        now: datetime | None = None,
    ) -> list[MarketSignal]:
        since = ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat()
        clauses = ["published_at >= ?"]
        params: list[Any] = [since]
        if region_id and region_id != "reg_national":
            clauses.append("(region_id = ? OR region_id = 'reg_national')")
            params.append(region_id)
        if role_family_id:
            clauses.append("(role_family_id = ? OR role_family_id IS NULL)")
            params.append(role_family_id)
        sql = (
            "SELECT * FROM intel_market_signals WHERE "
            + " AND ".join(clauses)
            + " ORDER BY published_at DESC LIMIT ?"
        )
        params.append(limit)
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            MarketSignal(
                signal_id=r["signal_id"],
                doc_id=r["doc_id"],
                region_id=r["region_id"],
                region_name=r["region_name"],
                role_family_id=r["role_family_id"],
                topic=r["topic"],
                sentiment=r["sentiment"],
                summary=r["summary"],
                skill_ids=json.loads(r["skill_ids_json"] or "[]"),
                confidence=float(r["confidence"]),
                source_name=r["source_name"],
                source_url=r["source_url"],
                extractor=r["extractor"],
                published_at=datetime.fromisoformat(r["published_at"]),
            )
            for r in rows
        ]

    def upsert_project(self, project: LearningProject) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO intel_learning_projects (
                    project_id, doc_id, repo_url, name, description, language,
                    stars, difficulty, est_hours, anti_template_score, weekend_buildable,
                    skill_ids_json, skill_names_json, topics_json, source_name, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(repo_url) DO UPDATE SET
                    description = excluded.description,
                    stars = excluded.stars,
                    difficulty = excluded.difficulty,
                    est_hours = excluded.est_hours,
                    anti_template_score = excluded.anti_template_score,
                    weekend_buildable = excluded.weekend_buildable,
                    skill_ids_json = excluded.skill_ids_json,
                    skill_names_json = excluded.skill_names_json,
                    topics_json = excluded.topics_json,
                    updated_at = excluded.updated_at
                """,
                (
                    project.project_id,
                    project.doc_id,
                    project.repo_url,
                    project.name,
                    project.description,
                    project.language,
                    project.stars,
                    project.difficulty,
                    project.est_hours,
                    project.anti_template_score,
                    1 if project.weekend_buildable else 0,
                    json.dumps(project.skill_ids, ensure_ascii=False),
                    json.dumps(project.skill_names, ensure_ascii=False),
                    json.dumps(project.topics, ensure_ascii=False),
                    project.source_name,
                    project.updated_at.isoformat(),
                ),
            )

    def search_projects(
        self,
        *,
        skill_id: str | None = None,
        difficulty: str | None = None,
        keyword: str | None = None,
        max_hours: int | None = None,
        limit: int = 15,
    ) -> list[LearningProject]:
        clauses: list[str] = []
        params: list[Any] = []
        if skill_id:
            clauses.append("skill_ids_json LIKE ?")
            params.append(f'%"{skill_id}"%')
        if difficulty:
            clauses.append("difficulty = ?")
            params.append(difficulty)
        if max_hours is not None and max_hours > 0:
            clauses.append("est_hours <= ?")
            params.append(max_hours)
        if keyword:
            clauses.append("(name LIKE ? OR description LIKE ? OR topics_json LIKE ?)")
            like = f"%{keyword}%"
            params.extend([like, like, like])
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM intel_learning_projects {where} ORDER BY stars DESC LIMIT ?"
        params.append(limit)
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            LearningProject(
                project_id=r["project_id"],
                doc_id=r["doc_id"],
                repo_url=r["repo_url"],
                name=r["name"],
                description=r["description"],
                language=r["language"],
                stars=int(r["stars"]),
                difficulty=r["difficulty"],
                est_hours=int(r["est_hours"]),
                anti_template_score=float(r["anti_template_score"]),
                weekend_buildable=bool(r["weekend_buildable"]),
                skill_ids=json.loads(r["skill_ids_json"] or "[]"),
                skill_names=json.loads(r["skill_names_json"] or "[]"),
                topics=json.loads(r["topics_json"] or "[]"),
                source_name=r["source_name"],
                updated_at=datetime.fromisoformat(r["updated_at"]),
            )
            for r in rows
        ]

    def counts(self) -> dict[str, int]:
        with self.db.connect() as conn:
            active_jobs = conn.execute(
                "SELECT COUNT(*) AS c FROM intel_job_postings WHERE status = 'active'"
            ).fetchone()["c"]
            expired_jobs = conn.execute(
                "SELECT COUNT(*) AS c FROM intel_job_postings WHERE status = 'expired'"
            ).fetchone()["c"]
            signals = conn.execute("SELECT COUNT(*) AS c FROM intel_market_signals").fetchone()["c"]
            projects = conn.execute("SELECT COUNT(*) AS c FROM intel_learning_projects").fetchone()["c"]
        return {
            "active_jobs": int(active_jobs),
            "expired_jobs": int(expired_jobs),
            "market_signals": int(signals),
            "learning_projects": int(projects),
        }
