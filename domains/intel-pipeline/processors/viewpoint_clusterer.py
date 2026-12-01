"""L2 processor: Viewpoint Clusterer + 3-Gate Reflective Critic for anti-spam, evidence-grounded Push."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Sequence


@dataclass(frozen=True)
class ViewpointItem:
    doc_id: str
    source_name: str
    topic_tag: str
    summary: str
    sentiment: str = "neutral"  # "positive" | "neutral" | "caution"
    counter_point: str = ""
    related_skills: tuple[str, ...] = ()


@dataclass(frozen=True)
class ClusteredViewpoint:
    topic_tag: str
    sample_count: int
    distinct_sources: int
    consensus_summary: str
    counter_viewpoints: list[str]
    doc_ids: list[str]
    dominant_sentiment: str
    critic_passed: bool
    critic_rejection_reasons: list[str] = field(default_factory=list)


def _topic_similarity(a: str, b: str) -> float:
    ta = set(a.lower().replace("_", " ").split())
    tb = set(b.lower().replace("_", " ").split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def cluster_viewpoints_and_critic_gate(
    items: Sequence[ViewpointItem],
    *,
    recent_pushed_topics: Sequence[str] = (),
    min_samples: int = 5,
    min_distinct_sources: int = 2,
    dedupe_similarity_threshold: float = 0.85,
) -> list[ClusteredViewpoint]:
    """Cluster viewpoint items by topic and run the 3-Gate Critic before allowing NoveltySignal push.

    Critic Gates:
    1) sample_count >= min_samples AND distinct_sources >= min_distinct_sources (anti-spam)
    2) 100% doc_id provenance grounded (anti-hallucination)
    3) Not semantically duplicate of recent_pushed_topics within 7 days (Jaccard < 0.85)
    """
    groups: dict[str, list[ViewpointItem]] = defaultdict(list)
    for it in items:
        groups[it.topic_tag.strip().lower()].append(it)

    results: list[ClusteredViewpoint] = []
    for topic, grp in sorted(groups.items()):
        doc_ids = [g.doc_id for g in grp if g.doc_id]
        sources = {g.source_name.strip().lower() for g in grp if g.source_name.strip()}
        counters = [g.counter_point.strip() for g in grp if g.counter_point.strip()]
        sentiments = [g.sentiment for g in grp]
        dom_sentiment = max(set(sentiments), key=sentiments.count) if sentiments else "neutral"

        reasons: list[str] = []
        if len(grp) < min_samples:
            reasons.append(f"insufficient_samples:{len(grp)}<{min_samples}")
        if len(sources) < min_distinct_sources:
            reasons.append(f"single_source_bias:{len(sources)}<{min_distinct_sources}")
        if len(doc_ids) != len(grp):
            reasons.append("ungrounded_missing_doc_id")
        if any(_topic_similarity(topic, prev) >= dedupe_similarity_threshold for prev in recent_pushed_topics):
            reasons.append("duplicate_recent_7d_push")

        consensus = f"共 {len(grp)} 篇来自 {len(sources)} 个独立来源的讨论聚焦「{topic}」：{grp[0].summary}"
        results.append(
            ClusteredViewpoint(
                topic_tag=topic,
                sample_count=len(grp),
                distinct_sources=len(sources),
                consensus_summary=consensus,
                counter_viewpoints=counters[:3],
                doc_ids=doc_ids,
                dominant_sentiment=dom_sentiment,
                critic_passed=len(reasons) == 0,
                critic_rejection_reasons=reasons,
            )
        )

    return results
