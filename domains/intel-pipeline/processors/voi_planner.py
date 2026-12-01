"""L2 processor: Value-of-Information (VOI) Bandit Collector Planner with failure circuit-breaker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class CollectionArm:
    source: str
    query_term: str
    gap_urgency: float = 0.0  # [0, 1] from intel_collection_targets
    staleness: float = 0.5  # [0, 1] time since last successful run
    effective_yield: float = 0.5  # [0, 1] non-noise yield rate
    cost: float = 0.1  # [0, 1] relative API/rate-limit cost
    consecutive_failures: int = 0


@dataclass(frozen=True)
class PlannedCollectionTask:
    source: str
    query_term: str
    voi_score: float


def plan_voi_collection_order(
    arms: Sequence[CollectionArm],
    *,
    max_tasks: int = 10,
    failure_backoff_threshold: int = 3,
) -> tuple[list[PlannedCollectionTask], list[str]]:
    """Rank collection arms by Value-of-Information while circuit-breaking failing sources.

    Returns (selected_tasks, circuit_broken_sources).
    """
    selected: list[PlannedCollectionTask] = []
    broken: list[str] = []

    for arm in arms:
        if arm.consecutive_failures >= failure_backoff_threshold:
            broken.append(f"{arm.source}:{arm.query_term}")
            continue
        voi = (
            0.45 * max(0.0, min(1.0, arm.gap_urgency))
            + 0.25 * max(0.0, min(1.0, arm.staleness))
            + 0.30 * max(0.0, min(1.0, arm.effective_yield))
            - 0.15 * max(0.0, min(1.0, arm.cost))
        )
        selected.append(PlannedCollectionTask(source=arm.source, query_term=arm.query_term, voi_score=round(voi, 4)))

    selected.sort(key=lambda t: (-t.voi_score, t.source, t.query_term))
    return selected[:max_tasks], broken
