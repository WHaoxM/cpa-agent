"""Dynamic Context Knapsack packer (L3) with explicit truncation manifest & continuation pointers.

Value density: v_i = relevance * exp(-decay * age_days) * authority_weight
Never silently drops context: omitted items are explicitly returned in `truncated_refs`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Sequence


@dataclass(frozen=True)
class ContextCandidate:
    item_id: str
    source_type: str  # "memory" | "wiki" | "tool_output" | "history"
    content: str
    token_cost: int
    relevance: float  # [0, 1]
    age_days: float = 0.0
    authority_weight: float = 1.0
    pinned: bool = False


@dataclass(frozen=True)
class ContextPackResult:
    selected: list[ContextCandidate]
    used_tokens: int
    budget_tokens: int
    truncated: bool
    truncated_refs: list[dict[str, str | int]] = field(default_factory=list)


def pack_context_knapsack(
    candidates: Sequence[ContextCandidate],
    *,
    token_budget: int,
    decay_lambda: float = 0.03,
) -> ContextPackResult:
    """Pack highest value-density context items within token_budget and explicitly track omissions."""
    budget = max(0, int(token_budget))
    selected: list[ContextCandidate] = []
    omitted: list[ContextCandidate] = []
    used = 0

    pinned_items = [c for c in candidates if c.pinned]
    flex_items = [c for c in candidates if not c.pinned]

    for item in pinned_items:
        cost = max(1, int(item.token_cost))
        if used + cost <= budget:
            selected.append(item)
            used += cost
        else:
            omitted.append(item)

    def _value_density(item: ContextCandidate) -> tuple[float, str]:
        cost = max(1, int(item.token_cost))
        decay = math.exp(-decay_lambda * max(0.0, float(item.age_days)))
        val = max(0.0, float(item.relevance)) * decay * max(0.1, float(item.authority_weight))
        return (val / cost, item.item_id)

    ranked_flex = sorted(flex_items, key=_value_density, reverse=True)
    for item in ranked_flex:
        cost = max(1, int(item.token_cost))
        if used + cost <= budget:
            selected.append(item)
            used += cost
        else:
            omitted.append(item)

    truncated_refs = [
        {
            "item_id": c.item_id,
            "source_type": c.source_type,
            "token_cost": int(c.token_cost),
            "continuation_hint": f"read_item:{c.source_type}:{c.item_id}",
        }
        for c in omitted
    ]
    return ContextPackResult(
        selected=selected,
        used_tokens=used,
        budget_tokens=budget,
        truncated=bool(omitted),
        truncated_refs=truncated_refs,
    )
