"""Shared runtime container wiring stores, processors, collectors, and Gold query facades."""

from __future__ import annotations

from typing import Any

import yaml

from collectors.web_search_collector import WebSearchCollector
from contracts.config import IntelConfig
from contracts.metrics import IntelBrief, LiveSearchResult, SkillGraphView
from contracts.taxonomy import EntityType
from processors.deduplicator import FactDeduplicator
from processors.fact_extractor import FactExtractor
from processors.gold_aggregator import GoldAggregator
from processors.graph_projector import GraphProjector
from processors.normalizer import TaxonomyNormalizer
from processors.project_ranker import ProjectRanker
from processors.query_planner import QueryPlanner
from processors.taxonomy_curator import TaxonomyCurator
from storage.bronze_store import BronzeStore
from storage.database import IntelDatabase
from storage.gold_store import GoldStore, PublicGraphStore
from storage.silver_store import SilverStore
from storage.target_store import TargetStore
from storage.taxonomy_store import TaxonomyStore


class IntelRuntime:
    def __init__(self, config: IntelConfig | None = None) -> None:
        self.config = config or IntelConfig.from_env()
        self.db = IntelDatabase(self.config)
        self.taxonomy = TaxonomyStore(self.db)
        self.bronze = BronzeStore(self.db)
        self.silver = SilverStore(self.db)
        self.gold = GoldStore(self.db)
        self.graph = PublicGraphStore(self.db, self.config)
        self.targets = TargetStore(self.db)

        # Ensure baseline seeds are always available
        if not self.taxonomy.list_entities():
            self.taxonomy.bootstrap_seeds()

        self.normalizer = TaxonomyNormalizer(self.taxonomy)
        self.curator = TaxonomyCurator(self.taxonomy)
        self.extractor = FactExtractor(self.config, self.normalizer)
        self.deduplicator = FactDeduplicator()
        self.aggregator = GoldAggregator(self.silver, self.gold, self.taxonomy)
        self.projector = GraphProjector(self.silver, self.graph, self.taxonomy)
        self.project_ranker = ProjectRanker()
        self.planner = QueryPlanner(self.taxonomy, self.targets)
        self.web_search = WebSearchCollector(self.config)

    def rank_projects(
        self,
        *,
        skill: str = "",
        difficulty: str = "",
        keyword: str = "",
        max_hours: int | None = None,
        missing_skills: list[str] | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        skill_node = self.taxonomy.resolve_alias(EntityType.SKILL, skill) if skill.strip() else None
        raw = self.silver.search_projects(
            skill_id=skill_node.entity_id if skill_node else None,
            difficulty=difficulty.strip().lower() or None,
            keyword=keyword.strip() or None,
            max_hours=max_hours,
            limit=max(limit * 3, 30),
        )
        missing_ids: list[str] = []
        for term in missing_skills or []:
            node = self.taxonomy.resolve_alias(EntityType.SKILL, term)
            if node is not None:
                missing_ids.append(node.entity_id)
        ranked = self.project_ranker.rank_for_skill_gaps(
            raw,
            missing_skill_ids=missing_ids or None,
            max_hours=max_hours,
        )
        return [
            {
                "rank_score": score,
                "name": p.name,
                "repo_url": p.repo_url,
                "stars": p.stars,
                "language": p.language,
                "difficulty": p.difficulty,
                "est_hours": p.est_hours,
                "anti_template_score": p.anti_template_score,
                "weekend_buildable": p.weekend_buildable,
                "skills": p.skill_names,
                "description": p.description,
            }
            for score, p in ranked[:limit]
        ]

    def load_sources_yaml(self) -> dict[str, Any]:
        path = self.config.sources_config_path
        if not path.is_file():
            return {}
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    def get_market_brief(
        self,
        *,
        region: str = "全国",
        role: str = "后端开发工程师",
        window_days: int = 30,
        record_gap_if_sparse: bool = True,
    ) -> IntelBrief:
        reg_node = self.normalizer.normalize_region(region)
        role_node = self.normalizer.normalize_role(role)
        win = 90 if window_days >= 60 else 30

        metrics = self.gold.get_latest_metrics(
            region_id=reg_node.entity_id,
            role_family_id=role_node.entity_id,
            window_days=win,
        )
        # Demand-driven data-gap feedback: if this exact region+role slice is missing or sparse,
        # enqueue dynamic collection targets so the next worker run prioritizes filling it.
        if record_gap_if_sparse and (metrics is None or metrics.sample_count < 5):
            self.targets.record_target(
                target_type="job",
                query_term=role_node.canonical_name,
                region_hint=reg_node.canonical_name,
                reason="data_gap",
            )
            self.targets.record_target(
                target_type="sentiment",
                query_term=role_node.canonical_name,
                region_hint=reg_node.canonical_name,
                reason="data_gap",
            )

        if metrics is None and reg_node.entity_id != "reg_national":
            metrics = self.gold.get_latest_metrics(
                region_id="reg_national",
                role_family_id=role_node.entity_id,
                window_days=win,
            )

        signals = self.silver.list_signals(
            region_id=reg_node.entity_id,
            role_family_id=role_node.entity_id,
            days=win,
            limit=5,
        )
        jobs = self.silver.search_jobs(
            region_id=reg_node.entity_id,
            role_family_id=role_node.entity_id,
            limit=5,
        )
        note = (
            f"Gold snapshot {metrics.snapshot_date} ({metrics.window_days}d window, n={metrics.sample_count})"
            if metrics
            else "No Gold snapshot yet for this slice (data-gap queued for next collection cycle)."
        )
        return IntelBrief(
            region_id=reg_node.entity_id,
            region_name=reg_node.canonical_name,
            role_family_id=role_node.entity_id,
            role_family_name=role_node.canonical_name,
            window_days=win,
            metrics=metrics,
            recent_signals=[
                {
                    "topic": s.topic,
                    "sentiment": s.sentiment,
                    "summary": s.summary[:180],
                    "source_url": s.source_url,
                    "published_at": s.published_at.date().isoformat(),
                }
                for s in signals
            ],
            sample_jobs=[
                {
                    "title": j.title,
                    "company": j.company,
                    "region": j.region_name,
                    "salary_k": [j.salary_min_k, j.salary_max_k]
                    if j.salary_min_k is not None
                    else None,
                    "skills": j.skill_names[:8],
                    "source_url": j.source_url,
                }
                for j in jobs
            ],
            data_freshness_note=note,
        )

    def query_skill_graph(self, *, query: str) -> SkillGraphView:
        # Try matching a skill first, then a role family
        skill = self.taxonomy.resolve_alias(EntityType.SKILL, query)
        if skill is not None:
            return self.graph.query_view(anchor_id=skill.entity_id, anchor_name=skill.canonical_name)
        role = self.normalizer.normalize_role(query)
        return self.graph.query_view(anchor_id=role.entity_id, anchor_name=role.canonical_name)

    def status_report(self) -> dict[str, Any]:
        return {
            "database_backend": self.db.backend_kind,
            "sqlite_path": str(self.db.sqlite_path),
            "taxonomy_version": self.taxonomy.get_version(),
            "taxonomy_counts": {
                "skills": len(self.taxonomy.list_entities(EntityType.SKILL)),
                "roles": len(self.taxonomy.list_entities(EntityType.ROLE)),
                "regions": len(self.taxonomy.list_entities(EntityType.REGION)),
                "pending_candidates": len(self.taxonomy.list_candidates(status="pending", limit=200)),
            },
            "pending_collection_targets": self.targets.pending_count(),
            "bronze_documents": self.bronze.count(),
            "silver_counts": self.silver.counts(),
            "gold_snapshots_30d": len(self.gold.list_latest_metrics(window_days=30, limit=200)),
            "public_graph_edges": self.graph.edge_count(),
            "capabilities": [c.model_dump() for c in self.config.capability_matrix()],
        }

    async def live_search_and_backfill(
        self,
        *,
        query: str,
        max_results: int = 5,
    ) -> LiveSearchResult:
        from pipelines.backfill_pipeline import BackfillPipeline

        res = await self.web_search.search(query, max_results=max_results)
        if res.skipped:
            return LiveSearchResult(
                status="not_configured",
                provider="",
                query=query,
                detail=res.skip_reason,
                required_env=["BOCHA_API_KEY", "TAVILY_API_KEY"],
            )
        if res.errors and not res.documents:
            return LiveSearchResult(
                status="error",
                provider=res.source_name,
                query=query,
                detail="; ".join(res.errors),
            )
        backfill = BackfillPipeline(self)
        summary = backfill.ingest_raw_documents(res.documents, kind="market_signal")
        return LiveSearchResult(
            status="ok",
            provider=res.source_name,
            query=query,
            items=[
                {
                    "title": d.title,
                    "url": d.url,
                    "snippet": d.raw_text[:240],
                }
                for d in res.documents
            ],
            backfilled_docs=summary.new_bronze_docs,
            detail=f"Backfilled {summary.new_bronze_docs} new doc(s) into Bronze->Silver->Gold.",
        )
