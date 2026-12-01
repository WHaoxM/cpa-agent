"""Two-stage tool & skill subgraph router for L3 DAG nodes.

Prevents attention dilution when 30+ tools exist across multiple domains by selecting only
the top-k relevant tools for each DAG node's intent & tags.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence


@dataclass(frozen=True)
class ToolRouteCandidate:
    name: str
    description: str
    tags: tuple[str, ...] = ()
    always_include: bool = False


def _tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", text.lower()) if t}


def route_tool_subgraph(
    query: str,
    candidates: Sequence[ToolRouteCandidate],
    *,
    required_tags: Sequence[str] = (),
    max_tools: int = 5,
) -> list[ToolRouteCandidate]:
    """Select a focused tool subgraph (<= max_tools) for the current DAG node."""
    q_tokens = _tokenize(query)
    req_tags = {t.lower() for t in required_tags if t}

    pinned: list[ToolRouteCandidate] = []
    scored: list[tuple[float, ToolRouteCandidate]] = []

    for cand in candidates:
        if cand.always_include:
            pinned.append(cand)
            continue
        c_tags = {t.lower() for t in cand.tags}
        tag_hits = len(c_tags & req_tags)
        text_tokens = _tokenize(f"{cand.name} {cand.description} {' '.join(cand.tags)}")
        overlap = len(q_tokens & text_tokens)
        score = 3.0 * tag_hits + 1.0 * overlap
        scored.append((score, cand))

    scored.sort(key=lambda item: (-item[0], item[1].name))
    remaining_slots = max(0, max_tools - len(pinned))
    selected = list(pinned) + [cand for score, cand in scored[:remaining_slots] if score > 0 or not q_tokens]
    return selected[:max_tools]
