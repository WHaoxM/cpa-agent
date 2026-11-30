"""Public knowledge graph projector (subgraphs 1/2/3 only, unified on (:Skill {skill_id}))."""

from __future__ import annotations

from collections import defaultdict

from contracts.metrics import GraphEdge
from storage.gold_store import PublicGraphStore
from storage.silver_store import SilverStore
from storage.taxonomy_store import TaxonomyStore


class GraphProjector:
    def __init__(
        self,
        silver_store: SilverStore,
        graph_store: PublicGraphStore,
        taxonomy_store: TaxonomyStore,
    ) -> None:
        self.silver = silver_store
        self.graph = graph_store
        self.taxonomy = taxonomy_store

    def project_all_public_subgraphs(self) -> int:
        edges: list[GraphEdge] = []
        edges.extend(self._build_job_skill_edges())
        edges.extend(self._build_prerequisite_edges())
        edges.extend(self._build_career_path_edges())
        edges.extend(self._build_skill_learning_edges())
        return self.graph.upsert_edges(edges)

    def _build_job_skill_edges(self) -> list[GraphEdge]:
        jobs = self.silver.list_jobs_in_window(days=90)
        role_totals: dict[str, int] = defaultdict(int)
        role_skill_counts: dict[tuple[str, str], int] = defaultdict(int)

        for job in jobs:
            role_totals[job.role_family_id] += 1
            for sid in set(job.skill_ids):
                role_skill_counts[(job.role_family_id, sid)] += 1

        edges: list[GraphEdge] = []
        for (role_id, skill_id), cnt in role_skill_counts.items():
            total = max(role_totals[role_id], 1)
            share = round(cnt / total, 3)
            role_node = self.taxonomy.get_entity(role_id)
            skill_node = self.taxonomy.get_entity(skill_id)
            relation = "REQUIRES" if share >= 0.35 else "PREFERS"
            edges.append(
                GraphEdge(
                    subgraph="job_skill",
                    source_label="JobPortrait",
                    source_id=role_id,
                    source_name=role_node.canonical_name if role_node else role_id,
                    relation=relation,
                    target_label="Skill",
                    target_id=skill_id,
                    target_name=skill_node.canonical_name if skill_node else skill_id,
                    weight=share,
                    properties={"count_90d": cnt, "role_total_90d": total},
                )
            )
        return edges

    def _build_prerequisite_edges(self) -> list[GraphEdge]:
        edges: list[GraphEdge] = []
        for skill_id, prereq_id in self.taxonomy.seed_prerequisites():
            s_node = self.taxonomy.get_entity(skill_id)
            p_node = self.taxonomy.get_entity(prereq_id)
            if not s_node or not p_node:
                continue
            edges.append(
                GraphEdge(
                    subgraph="job_skill",
                    source_label="Skill",
                    source_id=skill_id,
                    source_name=s_node.canonical_name,
                    relation="PREREQUISITE",
                    target_label="Skill",
                    target_id=prereq_id,
                    target_name=p_node.canonical_name,
                    weight=1.0,
                )
            )
        return edges

    def _build_career_path_edges(self) -> list[GraphEdge]:
        jobs = self.silver.list_jobs_in_window(days=90)
        role_skills: dict[str, set[str]] = defaultdict(set)
        for job in jobs:
            role_skills[job.role_family_id].update(job.skill_ids)

        edges: list[GraphEdge] = []
        for from_role, to_role, rel in self.taxonomy.seed_career_paths():
            f_node = self.taxonomy.get_entity(from_role)
            t_node = self.taxonomy.get_entity(to_role)
            if not f_node or not t_node:
                continue
            s_from = role_skills.get(from_role, set())
            s_to = role_skills.get(to_role, set())
            overlap = round(len(s_from & s_to) / len(s_from | s_to), 3) if (s_from and s_to) else 0.5
            edges.append(
                GraphEdge(
                    subgraph="career_path",
                    source_label="CareerNode",
                    source_id=from_role,
                    source_name=f_node.canonical_name,
                    relation=rel,
                    target_label="CareerNode",
                    target_id=to_role,
                    target_name=t_node.canonical_name,
                    weight=overlap,
                    properties={"skill_overlap": overlap},
                )
            )
        return edges

    def _build_skill_learning_edges(self) -> list[GraphEdge]:
        projects = self.silver.search_projects(limit=200)
        edges: list[GraphEdge] = []
        for proj in projects:
            weight = round(min(1.0, 0.3 + (proj.stars / 20000.0)), 3)
            for sid in set(proj.skill_ids):
                s_node = self.taxonomy.get_entity(sid)
                edges.append(
                    GraphEdge(
                        subgraph="skill_learning",
                        source_label="Skill",
                        source_id=sid,
                        source_name=s_node.canonical_name if s_node else sid,
                        relation="PRACTICED_BY",
                        target_label="ProjectNode",
                        target_id=proj.project_id,
                        target_name=proj.name,
                        weight=weight,
                        properties={
                            "repo_url": proj.repo_url,
                            "stars": proj.stars,
                            "difficulty": proj.difficulty,
                            "est_hours": proj.est_hours,
                        },
                    )
                )
        return edges
