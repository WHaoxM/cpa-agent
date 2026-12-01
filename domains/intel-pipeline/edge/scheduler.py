"""Standalone async periodic worker scheduler for intel-pipeline."""

from __future__ import annotations

import asyncio
import logging

from contracts.config import IntelConfig
from pipelines.job_intel_pipeline import JobIntelPipeline
from pipelines.project_radar_pipeline import ProjectRadarPipeline
from pipelines.runtime import IntelRuntime
from pipelines.sentiment_pipeline import SentimentPipeline

logger = logging.getLogger("intel_pipeline.scheduler")


async def run_forever(
    runtime: IntelRuntime | None = None,
    *,
    jobs_interval_sec: int = 6 * 3600,
    sentiment_interval_sec: int = 2 * 3600,
    projects_interval_sec: int = 24 * 3600,
) -> None:
    rt = runtime or IntelRuntime(IntelConfig.from_env())

    async def _loop(name: str, interval: int, coro_fn) -> None:
        while True:
            try:
                summary = await coro_fn()
                logger.info(
                    "pipeline=%s bronze_new=%s silver=%s gold=%s errors=%s",
                    name,
                    summary.new_bronze_docs,
                    summary.silver_records,
                    summary.gold_snapshots,
                    len(summary.errors),
                )
            except Exception as exc:
                logger.exception("pipeline=%s failed: %s", name, exc)
            await asyncio.sleep(interval)

    await asyncio.gather(
        _loop("jobs", jobs_interval_sec, lambda: JobIntelPipeline(rt).run()),
        _loop("sentiment", sentiment_interval_sec, lambda: SentimentPipeline(rt).run()),
        _loop("projects", projects_interval_sec, lambda: ProjectRadarPipeline(rt).run()),
    )
