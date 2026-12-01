"""Backfill pipeline: routes live search & sanitized platform feedback back into Bronze -> Silver -> Gold."""

from __future__ import annotations

from datetime import datetime, timezone

from contracts.facts import BackfillPayload
from contracts.metrics import PipelineRunSummary
from contracts.source import RawDocument, SourceType
from pipelines.runtime import IntelRuntime


class BackfillPipeline:
    def __init__(self, runtime: IntelRuntime) -> None:
        self.rt = runtime

    def ingest_feedback(self, payload: BackfillPayload) -> PipelineRunSummary:
        raw_doc = RawDocument(
            source_type=SourceType.PLATFORM_FEEDBACK,
            source_name=payload.source_name,
            url=payload.source_url,
            title=payload.title,
            raw_text=f"{payload.title}\n{payload.content}".strip(),
            raw_payload={
                "company": payload.company,
                "location": payload.region_hint,
                "region_hint": payload.region_hint,
                "role_hint": payload.role_hint,
                "salary_min_k": payload.salary_min_k,
                "salary_max_k": payload.salary_max_k,
                "kind": payload.kind,
            },
            published_at=payload.published_at or datetime.now(timezone.utc),
        ).ensure_identity()
        return self.ingest_raw_documents([raw_doc], kind=payload.kind)

    def ingest_raw_documents(
        self,
        docs: list[RawDocument],
        *,
        kind: str = "market_signal",
    ) -> PipelineRunSummary:
        summary = PipelineRunSummary(pipeline_name="backfill")
        summary.collected_docs = len(docs)

        for raw_doc in docs:
            saved_doc, is_new = self.rt.bronze.save_document(raw_doc)
            if is_new:
                summary.new_bronze_docs += 1
            if kind == "job_posting":
                job = self.rt.extractor.extract_job(saved_doc)
                self.rt.silver.upsert_job(job)
            else:
                signal = self.rt.extractor.extract_signal(saved_doc)
                self.rt.silver.upsert_signal(signal)
            self.rt.bronze.mark_status(saved_doc.doc_id, "extracted")
            summary.silver_records += 1

        agg = self.rt.aggregator.refresh_all()
        summary.gold_snapshots = agg["gold_snapshots"]
        summary.graph_edges_written = self.rt.projector.project_all_public_subgraphs()
        summary.finished_at = datetime.now(timezone.utc)
        return summary
