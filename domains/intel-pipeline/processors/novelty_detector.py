"""Novelty & belief-shift detector (L2 processor) for high-information-gain career signals.

Filters noisy day-to-day fluctuations; only emits structured NoveltySignal payloads when
quantitative trend z-score or qualitative viewpoint shift exceeds threshold.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Sequence


@dataclass(frozen=True)
class MetricObservation:
    topic_tag: str
    role_id: str
    region_name: str
    current_share: float  # e.g., 0.27 (27% of recent JDs)
    baseline_share: float  # e.g., 0.12 (12% historical baseline)
    baseline_std: float  # e.g., 0.04
    sample_count: int
    related_skills: tuple[str, ...] = ()
    sentiment: str = "neutral"  # "positive" | "neutral" | "caution"
    viewpoint_summary: str = ""
    nuance_and_limits: str = ""
    source_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class NoveltySignal:
    signal_id: str
    topic_tag: str
    novelty_score: float
    shift_type: str  # "trend_surge" | "belief_conflict" | "campus_event"
    sentiment: str
    related_skills: list[str]
    related_roles: list[str]
    fact_with_sample: str
    nuance_and_limits: str
    sample_count: int
    source_refs: list[str] = field(default_factory=list)


def detect_novelty_signals(
    observations: Sequence[MetricObservation],
    *,
    user_prior_beliefs: Sequence[str] = (),
    z_threshold: float = 2.0,
    min_samples: int = 5,
) -> tuple[list[NoveltySignal], int]:
    """Filter raw metric observations into high-gain NoveltySignals.

    Returns (emitted_signals, silently_stored_count).
    """
    emitted: list[NoveltySignal] = []
    silent_count = 0
    prior_blob = " ".join(user_prior_beliefs).lower()

    for obs in observations:
        if obs.sample_count < min_samples:
            silent_count += 1
            continue

        std = max(obs.baseline_std, 0.01)
        z_score = (obs.current_share - obs.baseline_share) / std
        belief_conflict = bool(
            obs.viewpoint_summary
            and prior_blob
            and any(sk.lower() in prior_blob for sk in obs.related_skills)
            and abs(obs.current_share - obs.baseline_share) >= 0.08
        )

        if abs(z_score) < z_threshold and not belief_conflict:
            silent_count += 1
            continue

        shift_type = "belief_conflict" if belief_conflict else "trend_surge"
        novelty_score = round(abs(z_score) + (1.0 if belief_conflict else 0.0), 3)
        raw_id = f"{obs.topic_tag}:{obs.role_id}:{obs.region_name}:{obs.sample_count}"
        signal_id = "nov_" + hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:12]

        fact = (
            f"近 30 天采集的 {obs.sample_count} 条{obs.region_name}{obs.role_id}样本中，"
            f"{obs.topic_tag} 提及比例从 {obs.baseline_share * 100:.0f}% 变化至 {obs.current_share * 100:.0f}%"
            + (f"（新观察：{obs.viewpoint_summary}）" if obs.viewpoint_summary else "。")
        )
        nuance = obs.nuance_and_limits or (
            f"该结论基于 {obs.sample_count} 条近期样本，不同公司层级与岗位阶段存在差异，需结合自身目标时间窗口判断是否跟进。"
        )

        emitted.append(
            NoveltySignal(
                signal_id=signal_id,
                topic_tag=obs.topic_tag,
                novelty_score=novelty_score,
                shift_type=shift_type,
                sentiment=obs.sentiment,
                related_skills=list(obs.related_skills),
                related_roles=[obs.role_id],
                fact_with_sample=fact,
                nuance_and_limits=nuance,
                sample_count=obs.sample_count,
                source_refs=list(obs.source_refs),
            )
        )

    emitted.sort(key=lambda s: (-s.novelty_score, s.signal_id))
    return emitted, silent_count
