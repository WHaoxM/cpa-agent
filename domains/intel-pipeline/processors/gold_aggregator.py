"""Deterministic Gold aggregator with 30d/90d exponential time decay and 60d expiry sweep."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone

from contracts.facts import JobPosting, MarketSignal
from contracts.metrics import RegionRoleMetrics, SkillFrequency
from storage.gold_store import GoldStore
from storage.silver_store import SilverStore
from storage.taxonomy_store import TaxonomyStore


def _time_decay_weight(published_at: datetime, now: datetime, half_life_days: float) -> float:
    pub = published_at if published_at.tzinfo else published_at.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - pub).total_seconds() / 86400.0)
    return math.pow(0.5, age_days / max(half_life_days, 1.0))


def _percentile(sorted_vals: list[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 1)
    idx = (len(sorted_vals) - 1) * p
    lo = int(math.floor(idx))
    hi = int(math.ceil(idx))
    if lo == hi:
        return round(sorted_vals[lo], 1)
    frac = idx - lo
    return round(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac, 1)


class GoldAggregator:
    def __init__(
        self,
        silver_store: SilverStore,
        gold_store: GoldStore,
        taxonomy_store: TaxonomyStore,
    ) -> None:
        self.silver = silver_store
        self.gold = gold_store
        self.taxonomy = taxonomy_store

    def refresh_all(
        self,
        *,
        windows: tuple[int, ...] = (30, 90),
        now: datetime | None = None,
    ) -> dict[str, int]:
        ref_now = now or datetime.now(timezone.utc)
        expired_count = self.silver.expire_stale_jobs(now=ref_now)
        snapshot_date = ref_now.strftime("%Y-%m-%d")
        snapshots_written = 0

        for window_days in windows:
            jobs = self.silver.list_jobs_in_window(days=window_days, now=ref_now)
            signals = self.silver.list_signals(days=window_days, limit=500, now=ref_now)
            buckets = self._group_buckets(jobs, signals)
            half_life = 15.0 if window_days <= 30 else 45.0

            for (region_id, role_id), (bucket_jobs, bucket_signals) in buckets.items():
                metrics = self._compute_bucket_metrics(
                    region_id=region_id,
                    role_family_id=role_id,
                    window_days=window_days,
                    snapshot_date=snapshot_date,
                    jobs=bucket_jobs,
                    signals=bucket_signals,
                    now=ref_now,
                    half_life_days=half_life,
                )
                self.gold.upsert_metrics(metrics)
                snapshots_written += 1

        return {"expired_jobs": expired_count, "gold_snapshots": snapshots_written}

    def _group_buckets(
        self,
        jobs: list[JobPosting],
        signals: list[MarketSignal],
    ) -> dict[tuple[str, str], tuple[list[JobPosting], list[MarketSignal]]]:
        job_groups: dict[tuple[str, str], list[JobPosting]] = defaultdict(list)
        sig_groups: dict[tuple[str, str], list[MarketSignal]] = defaultdict(list)

        for job in jobs:
            job_groups[(job.region_id, job.role_family_id)].append(job)
            # Also roll up into national view for each role
            if job.region_id != "reg_national":
                job_groups[("reg_national", job.role_family_id)].append(job)

        for sig in signals:
            role_id = sig.role_family_id or "role_backend"
            sig_groups[(sig.region_id, role_id)].append(sig)
            if sig.region_id != "reg_national":
                sig_groups[("reg_national", role_id)].append(sig)

        all_keys = set(job_groups.keys()) | set(sig_groups.keys())
        return {k: (job_groups.get(k, []), sig_groups.get(k, [])) for k in all_keys}

    def _compute_bucket_metrics(
        self,
        *,
        region_id: str,
        role_family_id: str,
        window_days: int,
        snapshot_date: str,
        jobs: list[JobPosting],
        signals: list[MarketSignal],
        now: datetime,
        half_life_days: float,
    ) -> RegionRoleMetrics:
        region_node = self.taxonomy.get_entity(region_id)
        role_node = self.taxonomy.get_entity(role_family_id)
        region_name = region_node.canonical_name if region_node else region_id
        role_name = role_node.canonical_name if role_node else role_family_id

        salary_mids: list[float] = []
        skill_counts: dict[str, int] = defaultdict(int)
        skill_weights: dict[str, float] = defaultdict(float)
        recent_half_count = 0
        older_half_count = 0
        half_window = window_days / 2.0

        for job in jobs:
            w = _time_decay_weight(job.published_at, now, half_life_days)
            pub = job.published_at if job.published_at.tzinfo else job.published_at.replace(tzinfo=timezone.utc)
            age_days = max(0.0, (now - pub).total_seconds() / 86400.0)
            if age_days <= half_window:
                recent_half_count += 1
            else:
                older_half_count += 1

            if job.salary_min_k is not None and job.salary_max_k is not None:
                salary_mids.append((job.salary_min_k + job.salary_max_k) / 2.0)
            elif job.salary_min_k is not None:
                salary_mids.append(job.salary_min_k)

            for sid in set(job.skill_ids):
                skill_counts[sid] += 1
                skill_weights[sid] += w

        salary_mids.sort()
        total_jobs = len(jobs)
        top_skills: list[SkillFrequency] = []
        for sid, weighted in sorted(skill_weights.items(), key=lambda kv: kv[1], reverse=True)[:12]:
            node = self.taxonomy.get_entity(sid)
            top_skills.append(
                SkillFrequency(
                    skill_id=sid,
                    canonical_name=node.canonical_name if node else sid,
                    count=skill_counts[sid],
                    weighted_score=round(weighted, 3),
                    share=round(skill_counts[sid] / total_jobs, 3) if total_jobs else 0.0,
                )
            )

        sentiment_dist = {"positive": 0, "neutral": 0, "negative": 0}
        for sig in signals:
            sentiment_dist[sig.sentiment] = sentiment_dist.get(sig.sentiment, 0) + 1

        trend_delta = 0.0
        if older_half_count > 0:
            trend_delta = round((recent_half_count - older_half_count) / older_half_count, 3)
        elif recent_half_count > 0:
            trend_delta = 1.0

        return RegionRoleMetrics(
            region_id=region_id,
            region_name=region_name,
            role_family_id=role_family_id,
            role_family_name=role_name,
            window_days=window_days,
            snapshot_date=snapshot_date,
            sample_count=total_jobs,
            salary_sample_count=len(salary_mids),
            salary_p25_k=_percentile(salary_mids, 0.25),
            salary_p50_k=_percentile(salary_mids, 0.50),
            salary_p75_k=_percentile(salary_mids, 0.75),
            top_skills=top_skills,
            sentiment_dist=sentiment_dist,
            trend_delta=trend_delta,
            computed_at=now,
        )
