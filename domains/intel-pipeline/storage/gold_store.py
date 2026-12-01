"""Gold layer metrics snapshots & Public Graph Store (Neo4j subgraphs 1/2/3 + local fallback)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from contracts.config import IntelConfig
from contracts.metrics import GraphEdge, RegionRoleMetrics, SkillFrequency, SkillGraphView
from storage.database import IntelDatabase

_ALLOWED_PUBLIC_SUBGRAPHS = {"job_skill", "career_path", "skill_learning"}
_FORBIDDEN_PRIVATE_LABELS = {"PersonalGraphSnapshot", "PersonalEntityMention"}


class GoldStore:
    def __init__(self, db: IntelDatabase) -> None:
        self.db = db

    def upsert_metrics(self, metrics: RegionRoleMetrics) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO intel_region_role_metrics (
                    region_id, region_name, role_family_id, role_family_name,
                    window_days, snapshot_date, sample_count, salary_sample_count,
                    salary_p25_k, salary_p50_k, salary_p75_k,
                    top_skills_json, sentiment_dist_json, trend_delta, computed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(region_id, role_family_id, window_days, snapshot_date) DO UPDATE SET
                    region_name = excluded.region_name,
                    role_family_name = excluded.role_family_name,
                    sample_count = excluded.sample_count,
                    salary_sample_count = excluded.salary_sample_count,
                    salary_p25_k = excluded.salary_p25_k,
                    salary_p50_k = excluded.salary_p50_k,
                    salary_p75_k = excluded.salary_p75_k,
                    top_skills_json = excluded.top_skills_json,
                    sentiment_dist_json = excluded.sentiment_dist_json,
                    trend_delta = excluded.trend_delta,
                    computed_at = excluded.computed_at
                """,
                (
                    metrics.region_id,
                    metrics.region_name,
                    metrics.role_family_id,
                    metrics.role_family_name,
                    metrics.window_days,
                    metrics.snapshot_date,
                    metrics.sample_count,
                    metrics.salary_sample_count,
                    metrics.salary_p25_k,
                    metrics.salary_p50_k,
                    metrics.salary_p75_k,
                    json.dumps([s.model_dump() for s in metrics.top_skills], ensure_ascii=False),
                    json.dumps(metrics.sentiment_dist, ensure_ascii=False),
                    metrics.trend_delta,
                    metrics.computed_at.isoformat(),
                ),
            )

    def get_latest_metrics(
        self,
        *,
        region_id: str,
        role_family_id: str,
        window_days: int = 30,
    ) -> RegionRoleMetrics | None:
        with self.db.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM intel_region_role_metrics
                WHERE region_id = ? AND role_family_id = ? AND window_days = ?
                ORDER BY snapshot_date DESC LIMIT 1
                """,
                (region_id, role_family_id, window_days),
            ).fetchone()
        if row is None:
            return None
        return self._row_to_metrics(row)

    def list_latest_metrics(self, *, window_days: int = 30, limit: int = 50) -> list[RegionRoleMetrics]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.* FROM intel_region_role_metrics m
                INNER JOIN (
                    SELECT region_id, role_family_id, window_days, MAX(snapshot_date) AS max_date
                    FROM intel_region_role_metrics
                    WHERE window_days = ?
                    GROUP BY region_id, role_family_id, window_days
                ) latest
                ON m.region_id = latest.region_id
                AND m.role_family_id = latest.role_family_id
                AND m.window_days = latest.window_days
                AND m.snapshot_date = latest.max_date
                ORDER BY m.sample_count DESC
                LIMIT ?
                """,
                (window_days, limit),
            ).fetchall()
        return [self._row_to_metrics(r) for r in rows]

    def _row_to_metrics(self, r: Any) -> RegionRoleMetrics:
        return RegionRoleMetrics(
            region_id=r["region_id"],
            region_name=r["region_name"],
            role_family_id=r["role_family_id"],
            role_family_name=r["role_family_name"],
            window_days=int(r["window_days"]),
            snapshot_date=r["snapshot_date"],
            sample_count=int(r["sample_count"]),
            salary_sample_count=int(r["salary_sample_count"]),
            salary_p25_k=r["salary_p25_k"],
            salary_p50_k=r["salary_p50_k"],
            salary_p75_k=r["salary_p75_k"],
            top_skills=[SkillFrequency(**item) for item in json.loads(r["top_skills_json"] or "[]")],
            sentiment_dist=json.loads(r["sentiment_dist_json"] or "{}"),
            trend_delta=float(r["trend_delta"]),
            computed_at=datetime.fromisoformat(r["computed_at"]),
        )


class PublicGraphStore:
    """Stores public knowledge graph subgraphs (1: job_skill, 2: career_path, 3: skill_learning).

    Hard boundary: strictly refuses any write targeting private personal graph labels
    (`PersonalGraphSnapshot` / `PersonalEntityMention`), which belong exclusively to `cpa-core`.
    """

    def __init__(self, db: IntelDatabase, config: IntelConfig) -> None:
        self.db = db
        self.config = config
        self.neo4j_enabled = bool(config.neo4j_uri and config.neo4j_password)

    def upsert_edges(self, edges: list[GraphEdge]) -> int:
        if not edges:
            return 0
        now = datetime.now(timezone.utc).isoformat()
        for edge in edges:
            if edge.subgraph not in _ALLOWED_PUBLIC_SUBGRAPHS:
                raise ValueError(f"Disallowed subgraph: {edge.subgraph}")
            if (
                edge.source_label in _FORBIDDEN_PRIVATE_LABELS
                or edge.target_label in _FORBIDDEN_PRIVATE_LABELS
            ):
                raise PermissionError(
                    "intel-pipeline is strictly forbidden from writing private personal graph nodes."
                )

        with self.db.connect() as conn:
            for edge in edges:
                conn.execute(
                    """
                    INSERT INTO intel_public_graph_edges (
                        subgraph, source_label, source_id, source_name,
                        relation, target_label, target_id, target_name,
                        weight, properties_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(subgraph, source_id, relation, target_id) DO UPDATE SET
                        source_name = excluded.source_name,
                        target_name = excluded.target_name,
                        weight = excluded.weight,
                        properties_json = excluded.properties_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        edge.subgraph,
                        edge.source_label,
                        edge.source_id,
                        edge.source_name,
                        edge.relation,
                        edge.target_label,
                        edge.target_id,
                        edge.target_name,
                        edge.weight,
                        json.dumps(edge.properties, ensure_ascii=False),
                        now,
                    ),
                )

        if self.neo4j_enabled:
            self._sync_to_neo4j(edges)
        return len(edges)

    def _sync_to_neo4j(self, edges: list[GraphEdge]) -> None:
        """Best-effort Neo4j projection using unified `(:Skill {skill_id})` anchor when driver is installed."""
        try:
            from neo4j import GraphDatabase  # type: ignore[import-not-found]
        except ImportError:
            return
        driver = GraphDatabase.driver(
            self.config.neo4j_uri,
            auth=(self.config.neo4j_user, self.config.neo4j_password),
        )
        try:
            with driver.session() as session:
                for edge in edges:
                    src_key = "skill_id" if edge.source_label == "Skill" else "node_id"
                    tgt_key = "skill_id" if edge.target_label == "Skill" else "node_id"
                    cypher = (
                        f"MERGE (a:{edge.source_label} {{{src_key}: $src_id}}) "
                        f"SET a.name = $src_name "
                        f"MERGE (b:{edge.target_label} {{{tgt_key}: $tgt_id}}) "
                        f"SET b.name = $tgt_name "
                        f"MERGE (a)-[r:{edge.relation}]->(b) "
                        f"SET r.weight = $weight, r.subgraph = $subgraph"
                    )
                    session.run(
                        cypher,
                        src_id=edge.source_id,
                        src_name=edge.source_name,
                        tgt_id=edge.target_id,
                        tgt_name=edge.target_name,
                        weight=edge.weight,
                        subgraph=edge.subgraph,
                    )
        finally:
            driver.close()

    def query_view(self, *, anchor_id: str, anchor_name: str) -> SkillGraphView:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM intel_public_graph_edges
                WHERE source_id = ? OR target_id = ?
                ORDER BY weight DESC
                """,
                (anchor_id, anchor_id),
            ).fetchall()

        edges = [
            GraphEdge(
                subgraph=r["subgraph"],
                source_label=r["source_label"],
                source_id=r["source_id"],
                source_name=r["source_name"],
                relation=r["relation"],
                target_label=r["target_label"],
                target_id=r["target_id"],
                target_name=r["target_name"],
                weight=float(r["weight"]),
                properties=json.loads(r["properties_json"] or "{}"),
            )
            for r in rows
        ]

        required_skills = [e for e in edges if e.subgraph == "job_skill" and e.relation in ("REQUIRES", "PREFERS")]
        prerequisites = [e for e in edges if e.subgraph == "job_skill" and e.relation == "PREREQUISITE"]
        career_transitions = [e for e in edges if e.subgraph == "career_path"]
        practice_projects = [e for e in edges if e.subgraph == "skill_learning"]

        # If anchor is a role, also pull practice projects for its top required skills
        if anchor_id.startswith("role_") and required_skills and not practice_projects:
            top_skill_ids = [e.target_id for e in required_skills[:5]]
            placeholders = ",".join("?" for _ in top_skill_ids)
            with self.db.connect() as conn:
                proj_rows = conn.execute(
                    f"""
                    SELECT * FROM intel_public_graph_edges
                    WHERE subgraph = 'skill_learning' AND source_id IN ({placeholders})
                    ORDER BY weight DESC LIMIT 10
                    """,
                    top_skill_ids,
                ).fetchall()
            practice_projects = [
                GraphEdge(
                    subgraph=r["subgraph"],
                    source_label=r["source_label"],
                    source_id=r["source_id"],
                    source_name=r["source_name"],
                    relation=r["relation"],
                    target_label=r["target_label"],
                    target_id=r["target_id"],
                    target_name=r["target_name"],
                    weight=float(r["weight"]),
                    properties=json.loads(r["properties_json"] or "{}"),
                )
                for r in proj_rows
            ]

        return SkillGraphView(
            anchor_id=anchor_id,
            anchor_name=anchor_name,
            required_skills=required_skills[:15],
            prerequisites=prerequisites[:10],
            career_transitions=career_transitions[:10],
            practice_projects=practice_projects[:10],
        )

    def edge_count(self) -> int:
        with self.db.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS c FROM intel_public_graph_edges").fetchone()
            return int(row["c"]) if row else 0
