"""Job intelligence pipeline: Collect -> Bronze -> Silver -> Gold metrics + Public Graph 1 & 2."""

from __future__ import annotations

from datetime import datetime, timezone

from collectors.ats_collector import AshbyCollector, GreenhouseCollector
from collectors.remotive_collector import RemotiveCollector
from collectors.tencent_collector import TencentCareersCollector
from contracts.metrics import PipelineRunSummary
from contracts.source import RawDocument
from pipelines.runtime import IntelRuntime


class JobIntelPipeline:
    def __init__(self, runtime: IntelRuntime) -> None:
        self.rt = runtime

    async def run(self, *, sources: list[str] | None = None) -> PipelineRunSummary:
        summary = PipelineRunSummary(pipeline_name="job_intel")
        cfg = (self.rt.load_sources_yaml().get("jobs") or {})
        enabled = set(sources) if sources else {"tencent", "ashby", "greenhouse", "remotive"}
        docs: list[RawDocument] = []

        if "tencent" in enabled and (cfg.get("tencent") or {}).get("enabled", True):
            t_cfg = cfg.get("tencent") or {}
            res = await TencentCareersCollector(self.rt.config).collect(
                keywords=t_cfg.get("keywords"),
                page_size=int(t_cfg.get("page_size", 10)),
                max_pages=int(t_cfg.get("max_pages", 1)),
            )
            docs.extend(res.documents)
            summary.errors.extend(res.errors)

        if "ashby" in enabled and (cfg.get("ashby") or {}).get("enabled", True):
            a_cfg = cfg.get("ashby") or {}
            res = await AshbyCollector(self.rt.config).collect(
                boards=a_cfg.get("boards"),
                limit_per_board=int(a_cfg.get("limit_per_board", 15)),
            )
            docs.extend(res.documents)
            summary.errors.extend(res.errors)

        if "greenhouse" in enabled and (cfg.get("greenhouse") or {}).get("enabled", True):
            g_cfg = cfg.get("greenhouse") or {}
            res = await GreenhouseCollector(self.rt.config).collect(
                boards=g_cfg.get("boards"),
                limit_per_board=int(g_cfg.get("limit_per_board", 15)),
            )
            docs.extend(res.documents)
            summary.errors.extend(res.errors)

        if "remotive" in enabled and (cfg.get("remotive") or {}).get("enabled", True):
            r_cfg = cfg.get("remotive") or {}
            res = await RemotiveCollector(self.rt.config).collect(
                categories=r_cfg.get("categories"),
                limit=int(r_cfg.get("limit", 20)),
            )
            docs.extend(res.documents)
            summary.errors.extend(res.errors)

        return self.process_documents(docs, summary=summary)

    def process_documents(
        self,
        docs: list[RawDocument],
        *,
        summary: PipelineRunSummary | None = None,
    ) -> PipelineRunSummary:
        summary = summary or PipelineRunSummary(pipeline_name="job_intel")
        summary.collected_docs += len(docs)

        extracted_jobs = []
        for raw_doc in docs:
            saved_doc, is_new = self.rt.bronze.save_document(raw_doc)
            if is_new:
                summary.new_bronze_docs += 1
            job = self.rt.extractor.extract_job(saved_doc)
            extracted_jobs.append(job)
            self.rt.bronze.mark_status(saved_doc.doc_id, "extracted")

        deduped = self.rt.deduplicator.deduplicate_jobs(extracted_jobs)
        for job in deduped:
            self.rt.silver.upsert_job(job)
        summary.silver_records = len(deduped)

        agg = self.rt.aggregator.refresh_all()
        summary.gold_snapshots = agg["gold_snapshots"]
        summary.graph_edges_written = self.rt.projector.project_all_public_subgraphs()
        summary.finished_at = datetime.now(timezone.utc)
        return summary
