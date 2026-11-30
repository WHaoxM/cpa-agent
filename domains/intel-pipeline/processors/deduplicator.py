"""Deterministic Silver fact deduplicator."""

from __future__ import annotations

from contracts.facts import JobPosting, LearningProject, MarketSignal


class FactDeduplicator:
    def deduplicate_jobs(self, jobs: list[JobPosting]) -> list[JobPosting]:
        seen: dict[str, JobPosting] = {}
        for job in jobs:
            key = (
                job.source_url.strip().lower()
                if job.source_url
                else f"{job.company.lower()}|{job.title.lower()}|{job.region_id}"
            )
            if key not in seen or job.published_at > seen[key].published_at:
                seen[key] = job
        return list(seen.values())

    def deduplicate_signals(self, signals: list[MarketSignal]) -> list[MarketSignal]:
        seen: dict[str, MarketSignal] = {}
        for sig in signals:
            key = sig.source_url.strip().lower() or sig.signal_id
            if key not in seen:
                seen[key] = sig
        return list(seen.values())

    def deduplicate_projects(self, projects: list[LearningProject]) -> list[LearningProject]:
        seen: dict[str, LearningProject] = {}
        for proj in projects:
            key = proj.repo_url.strip().lower()
            if key not in seen or proj.stars > seen[key].stars:
                seen[key] = proj
        return list(seen.values())
