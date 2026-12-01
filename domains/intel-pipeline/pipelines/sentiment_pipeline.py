"""Sentiment & industry pulse pipeline: RSS + optional RSSHub/TrendRadar -> Bronze -> Silver -> Gold."""

from __future__ import annotations

from datetime import datetime, timezone

from collectors.rss_collector import RssCollector, RssHubCollector
from collectors.trendradar_collector import TrendRadarCollector
from contracts.metrics import PipelineRunSummary
from contracts.source import RawDocument
from pipelines.runtime import IntelRuntime


class SentimentPipeline:
    def __init__(self, runtime: IntelRuntime) -> None:
        self.rt = runtime

    async def run(self) -> PipelineRunSummary:
        summary = PipelineRunSummary(pipeline_name="sentiment")
        cfg = (self.rt.load_sources_yaml().get("sentiment") or {})
        docs: list[RawDocument] = []

        rss_cfg = cfg.get("rss") or {}
        if rss_cfg.get("enabled", True):
            res = await RssCollector(self.rt.config).collect(
                feeds=rss_cfg.get("feeds") or [],
                limit_per_feed=int(rss_cfg.get("limit_per_feed", 12)),
            )
            docs.extend(res.documents)
            summary.errors.extend(res.errors)

        rsshub_cfg = cfg.get("rsshub") or {}
        if rsshub_cfg.get("enabled", True):
            res = await RssHubCollector(self.rt.config).collect(
                routes=rsshub_cfg.get("routes") or [],
                limit_per_feed=int(rsshub_cfg.get("limit_per_feed", 10)),
            )
            if res.skipped:
                summary.skipped_sources.append(f"{res.source_name}: {res.skip_reason}")
            else:
                docs.extend(res.documents)
                summary.errors.extend(res.errors)

        tr_cfg = cfg.get("trendradar") or {}
        if tr_cfg.get("enabled", True):
            topic_plan = self.rt.planner.plan_sentiment_topics(
                max_topics=int(tr_cfg.get("max_topics_per_run", 5))
            )
            res = await TrendRadarCollector(self.rt.config).collect(topics=topic_plan.queries)
            if res.skipped:
                summary.skipped_sources.append(f"{res.source_name}: {res.skip_reason}")
            else:
                docs.extend(res.documents)
                summary.errors.extend(res.errors)
                if topic_plan.consumed_target_ids:
                    self.rt.targets.mark_fulfilled(topic_plan.consumed_target_ids)

        return self.process_documents(docs, summary=summary)

    def process_documents(
        self,
        docs: list[RawDocument],
        *,
        summary: PipelineRunSummary | None = None,
    ) -> PipelineRunSummary:
        summary = summary or PipelineRunSummary(pipeline_name="sentiment")
        summary.collected_docs += len(docs)

        signals = []
        for raw_doc in docs:
            saved_doc, is_new = self.rt.bronze.save_document(raw_doc)
            if is_new:
                summary.new_bronze_docs += 1
            signals.append(self.rt.extractor.extract_signal(saved_doc))
            self.rt.bronze.mark_status(saved_doc.doc_id, "extracted")

        deduped = self.rt.deduplicator.deduplicate_signals(signals)
        for sig in deduped:
            self.rt.silver.upsert_signal(sig)
        summary.silver_records = len(deduped)

        agg = self.rt.aggregator.refresh_all()
        summary.gold_snapshots = agg["gold_snapshots"]
        summary.finished_at = datetime.now(timezone.utc)
        return summary
