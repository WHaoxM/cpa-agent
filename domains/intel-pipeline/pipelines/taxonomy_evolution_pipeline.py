"""Taxonomy evolution pipeline: sync ESCO, curate candidates, and re-normalize recent 30d Silver -> Gold."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from collectors.esco_collector import EscoTaxonomyCollector
from contracts.metrics import PipelineRunSummary
from contracts.taxonomy import EntityType
from pipelines.runtime import IntelRuntime


class TaxonomyEvolutionPipeline:
    def __init__(self, runtime: IntelRuntime) -> None:
        self.rt = runtime

    async def sync_esco(self) -> PipelineRunSummary:
        summary = PipelineRunSummary(pipeline_name="taxonomy_esco_sync")
        cfg = (self.rt.load_sources_yaml().get("taxonomy") or {}).get("esco") or {}
        plan = self.rt.planner.plan_esco_queries(
            max_queries=int(cfg.get("max_queries_per_run", 5))
        )
        res = await EscoTaxonomyCollector(self.rt.config).collect(
            queries=plan.queries,
            limit_per_query=int(cfg.get("limit_per_query", 5)),
        )
        summary.collected_docs = len(res.documents)
        summary.errors.extend(res.errors)

        titles: list[str] = []
        for doc in res.documents:
            saved_doc, is_new = self.rt.bronze.save_document(doc)
            if is_new:
                summary.new_bronze_docs += 1
            titles.append(saved_doc.title)
            self.rt.bronze.mark_status(saved_doc.doc_id, "extracted")

        self.rt.curator.ingest_esco_skills(titles)
        summary.silver_records = len(titles)
        summary.finished_at = datetime.now(timezone.utc)
        return summary

    def decide_and_backfill(
        self,
        *,
        entity_type: EntityType,
        term: str,
        action: Literal["promote", "merge", "reject"],
        canonical_name: str | None = None,
        category: str = "discovered",
        target_entity_id: str | None = None,
        backfill_days: int = 30,
    ) -> dict[str, object]:
        decision = self.rt.curator.decide(
            entity_type=entity_type,
            term=term,
            action=action,
            canonical_name=canonical_name,
            category=category,
            target_entity_id=target_entity_id,
        )
        renormalized = 0
        gold_snapshots = 0
        graph_edges = 0

        if action in ("promote", "merge") and entity_type == EntityType.SKILL:
            jobs = self.rt.silver.list_jobs_in_window(days=backfill_days)
            for job in jobs:
                combined = f"{job.title} {job.summary} {' '.join(job.raw_skills)}"
                norm = self.rt.normalizer.normalize_skills(
                    text=combined,
                    explicit_terms=job.raw_skills,
                    record_candidates=False,
                )
                merged_ids = list(dict.fromkeys([*job.skill_ids, *norm.matched_ids]))
                if merged_ids != job.skill_ids:
                    job.skill_ids = merged_ids
                    job.skill_names = [
                        (
                            self.rt.taxonomy.get_entity(sid).canonical_name
                            if self.rt.taxonomy.get_entity(sid)
                            else sid
                        )
                        for sid in merged_ids
                    ]
                    self.rt.silver.upsert_job(job)
                    renormalized += 1
            agg = self.rt.aggregator.refresh_all()
            gold_snapshots = agg["gold_snapshots"]
            graph_edges = self.rt.projector.project_all_public_subgraphs()

        return {
            **decision,
            "renormalized_jobs": renormalized,
            "gold_snapshots": gold_snapshots,
            "graph_edges_written": graph_edges,
        }
