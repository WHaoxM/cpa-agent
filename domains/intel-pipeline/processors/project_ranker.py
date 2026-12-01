"""Deterministic skill-gap Set-Cover heuristic ranker for anti-template hands-on projects."""

from __future__ import annotations

import math

from contracts.facts import LearningProject


class ProjectRanker:
    """Ranks hands-on projects by missing-skill coverage per log-hour, weighted by anti-template quality.

        Rank = (|S_proj ∩ G| + 0.25) / log2(est_hours + 2) * anti_template_score
    """

    def rank_for_skill_gaps(
        self,
        projects: list[LearningProject],
        *,
        missing_skill_ids: list[str] | None = None,
        max_hours: int | None = None,
        min_anti_template_score: float = 0.4,
    ) -> list[tuple[float, LearningProject]]:
        gap_set = set(missing_skill_ids or [])
        scored: list[tuple[float, LearningProject]] = []

        for proj in projects:
            if proj.anti_template_score < min_anti_template_score:
                continue
            if max_hours is not None and max_hours > 0 and proj.est_hours > max_hours:
                continue

            overlap = len(set(proj.skill_ids) & gap_set) if gap_set else len(set(proj.skill_ids))
            effort_denom = math.log2(max(1, proj.est_hours) + 2.0)
            star_bonus = min(0.3, math.log10(max(1, proj.stars)) * 0.06)
            rank_score = round(((overlap + 0.25) / effort_denom) * proj.anti_template_score + star_bonus, 4)
            scored.append((rank_score, proj))

        scored.sort(key=lambda item: item[0], reverse=True)
        return scored
