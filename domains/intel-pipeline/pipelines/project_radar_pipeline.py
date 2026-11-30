"""Hands-on learning project radar pipeline: GitHub -> Bronze -> Silver -> Public Graph 3."""

from __future__ import annotations

from datetime import datetime, timezone

from collectors.github_projects_collector import GitHubProjectsCollector
from contracts.metrics import PipelineRunSummary
from contracts.source import RawDocument
from pipelines.runtime import IntelRuntime


class ProjectRadarPipeline:
    def __init__(self, runtime: IntelRuntime) -> None:
        self.rt = runtime

    async def run(self) -> PipelineRunSummary:
        summary = PipelineRunSummary(pipeline_name="project_radar")
        cfg = (self.rt.load_sources_yaml().get("projects") or {}).get("github") or {}
        plan = self.rt.planner.plan_github_project_queries(
            max_queries=int(cfg.get("max_queries_per_run", 5))
        )
        res = await GitHubProjectsCollector(self.rt.config).collect(
            queries=plan.queries,
            per_query_limit=int(cfg.get("per_query_limit", 8)),
        )
        summary.errors.extend(res.errors)
        if plan.consumed_target_ids:
            self.rt.targets.mark_fulfilled(plan.consumed_target_ids)
        return self.process_documents(res.documents, summary=summary)

    def process_documents(
        self,
        docs: list[RawDocument],
        *,
        summary: PipelineRunSummary | None = None,
    ) -> PipelineRunSummary:
        summary = summary or PipelineRunSummary(pipeline_name="project_radar")
        summary.collected_docs += len(docs)

        projects = []
        for raw_doc in docs:
            saved_doc, is_new = self.rt.bronze.save_document(raw_doc)
            if is_new:
                summary.new_bronze_docs += 1
            projects.append(self.rt.extractor.extract_project(saved_doc))
            self.rt.bronze.mark_status(saved_doc.doc_id, "extracted")

        deduped = self.rt.deduplicator.deduplicate_projects(projects)
        for proj in deduped:
            self.rt.silver.upsert_project(proj)
        summary.silver_records = len(deduped)
        summary.graph_edges_written = self.rt.projector.project_all_public_subgraphs()
        summary.finished_at = datetime.now(timezone.utc)
        return summary
