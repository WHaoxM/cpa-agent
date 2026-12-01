"""Runtime extension: 4-stage Information-to-Comfort Gate (anti-anxiety pacing, MMR diversity, 4-part analysis).

Ensures newly collected market trends or viewpoint shifts feel helpful, grounded, and calm:
- Stage 2: Personal Impact Radius (`action_now` | `reassure_and_watch` | `ignore`)
- Stage 3: Anxiety Circuit-Breaker + MMR Diversity Selection
- Stage 4: 4-Part Progressive Analysis Card conforming to `packages/contracts/ui_card.schema.json`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Sequence

ImpactClass = Literal["action_now", "reassure_and_watch", "ignore"]


@dataclass(frozen=True)
class IncomingNoveltyEvent:
    signal_id: str
    topic_tag: str
    novelty_score: float
    sentiment: Literal["positive", "neutral", "caution"]
    related_skills: tuple[str, ...]
    related_roles: tuple[str, ...]
    fact_with_sample: str
    nuance_and_limits: str
    sample_count: int
    source_refs: tuple[str, ...] = ()


def classify_personal_impact(
    event: IncomingNoveltyEvent,
    *,
    user_skills: set[str],
    target_roles: set[str],
    hype_threshold: float = 2.5,
) -> ImpactClass:
    """Classify a high-gain novelty signal into action_now, reassure_and_watch (anti-anxiety), or ignore."""
    ev_roles = {r.lower() for r in event.related_roles}
    ev_skills = {s.lower() for s in event.related_skills}
    u_roles = {r.lower() for r in target_roles}
    u_skills = {s.lower() for s in user_skills}

    role_hit = bool(ev_roles & u_roles)
    skill_hit = bool(ev_skills & u_skills)

    if role_hit and (skill_hit or event.novelty_score >= 2.0):
        return "action_now"
    # High industry hype NOT matching user's current role/stage -> proactively reassure user not to FOMO!
    if event.novelty_score >= hype_threshold and (skill_hit or not role_hit):
        return "reassure_and_watch"
    return "ignore"


def build_four_part_comfort_card(
    event: IncomingNoveltyEvent,
    impact: ImpactClass,
    *,
    personal_anchor: str,
    next_step_override: str = "",
) -> dict[str, Any]:
    """Build a three-layer UI card (ui_card.schema.json) with 4-part calm analytical framing."""
    if impact == "reassure_and_watch":
        title = f"降噪观察：{event.topic_tag}（现阶段可先不跟风）"
        next_step = next_step_override or "当前阶段无需打断你的主线计划；保持现有节奏即可，后续若进入目标岗硬门槛我会再提醒。"
        evidence_status = "verified" if event.sample_count >= 5 else "insufficient"
    else:
        title = f"新风向分析：{event.topic_tag}"
        next_step = next_step_override or "建议今天花 15 分钟对照目标 JD 核对 1 条关键能力，决定是否纳入下周微调。"
        evidence_status = (
            "insufficient"
            if event.sample_count < 5
            else ("adverse" if event.sentiment == "caution" else "verified")
        )

    return {
        "card_type": "comfort_novelty_analysis",
        "title": title,
        "summary": event.fact_with_sample,
        "data": {
            "conclusion": f"{event.fact_with_sample} {personal_anchor}",
            "evidence_status": evidence_status,
            "evidence_refs": list(event.source_refs) or [f"sample_count:{event.sample_count}"],
            "next_action": next_step,
            "impact_class": impact,
            "sentiment": event.sentiment,
            "four_part_analysis": {
                "fact_with_sample": event.fact_with_sample,
                "personal_anchor": personal_anchor,
                "nuance_and_limits": event.nuance_and_limits,
                "next_step_or_exempt": next_step,
            },
        },
    }


def apply_anxiety_circuit_breaker(
    items: Sequence[dict[str, Any]],
    *,
    recent_adverse_count: int,
    max_caution_when_stressed: int = 1,
) -> list[dict[str, Any]]:
    """Prevent anxiety overload by capping caution/negative cards when user recently hit adverse funnel events."""
    if recent_adverse_count <= 0:
        return list(items)

    kept: list[dict[str, Any]] = []
    caution_used = 0
    for item in items:
        sentiment = str(
            item.get("sentiment")
            or (item.get("data") or {}).get("sentiment")
            or "neutral"
        ).lower()
        if sentiment == "caution":
            if caution_used >= max_caution_when_stressed:
                continue
            caution_used += 1
        kept.append(item)
    return kept


def select_mmr_diverse_top_k(
    scored_items: Sequence[tuple[float, dict[str, Any]]],
    *,
    k: int = 3,
    mmr_lambda: float = 0.72,
) -> list[dict[str, Any]]:
    """Maximal Marginal Relevance (MMR) selection ensuring Today Top-K topics stay orthogonal."""
    pool = list(scored_items)
    selected: list[dict[str, Any]] = []
    selected_topics: list[str] = []

    def _topic_of(item: dict[str, Any]) -> str:
        return str(item.get("topic_tag") or "general").strip().lower()

    while pool and len(selected) < k:
        best_idx = 0
        best_mmr = float("-inf")
        for idx, (rel_score, item) in enumerate(pool):
            t = _topic_of(item)
            max_sim = 1.0 if t in selected_topics else 0.0
            mmr = mmr_lambda * rel_score - (1.0 - mmr_lambda) * max_sim
            if mmr > best_mmr:
                best_mmr = mmr
                best_idx = idx
        _, chosen = pool.pop(best_idx)
        selected.append(chosen)
        selected_topics.append(_topic_of(chosen))

    return selected
