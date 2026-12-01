"""Public career graph algorithms (L2 processor): PPR, Prerequisite DAG learning path, Role Pareto Frontier.

References:
- HippoRAG (Personalized PageRank over heterogeneous Knowledge Graphs)
- Multi-objective Pareto Dominance for realistic career role transitions.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Mapping, Sequence


def compute_personalized_pagerank(
    adjacency: Mapping[str, Mapping[str, float]],
    restart_vector: Mapping[str, float],
    *,
    damping: float = 0.80,
    max_iter: int = 60,
    tol: float = 1e-6,
) -> dict[str, float]:
    """Sparse power-iteration Personalized PageRank over a weighted heterogeneous graph.

    p = (1 - damping) * r + damping * W^T * p
    """
    nodes = set(adjacency.keys()) | set(restart_vector.keys())
    for nbrs in adjacency.values():
        nodes.update(nbrs.keys())
    if not nodes:
        return {}

    r_sum = sum(max(0.0, float(v)) for v in restart_vector.values())
    if r_sum <= 0.0:
        r = {n: 1.0 / len(nodes) for n in nodes}
    else:
        r = {n: max(0.0, float(restart_vector.get(n, 0.0))) / r_sum for n in nodes}

    out_sums: dict[str, float] = {}
    for u in nodes:
        nbrs = adjacency.get(u, {})
        out_sums[u] = sum(max(0.0, float(w)) for w in nbrs.values())

    p = dict(r)
    for _ in range(max_iter):
        next_p = {n: (1.0 - damping) * r[n] for n in nodes}
        dangling_mass = 0.0
        for u in nodes:
            pu = p[u]
            if pu == 0.0:
                continue
            deg = out_sums[u]
            if deg <= 0.0:
                dangling_mass += pu
                continue
            for v, w in adjacency.get(u, {}).items():
                wf = max(0.0, float(w))
                if wf > 0.0:
                    next_p[v] += damping * pu * (wf / deg)
        if dangling_mass > 0.0:
            for n in nodes:
                next_p[n] += damping * dangling_mass * r[n]

        diff = sum(abs(next_p[n] - p[n]) for n in nodes)
        p = next_p
        if diff < tol:
            break

    return dict(sorted(p.items(), key=lambda kv: (-kv[1], kv[0])))


@dataclass(frozen=True)
class SkillNodeSpec:
    skill_id: str
    role_weight: float
    est_hours: float


@dataclass(frozen=True)
class LearningPathPlan:
    ordered_skills: list[str]
    total_hours: float
    total_role_weight: float
    skipped_over_budget: list[str]


def plan_prerequisite_learning_path(
    skills: Sequence[SkillNodeSpec],
    prereq_edges: Sequence[tuple[str, str]],
    owned_skills: set[str],
    *,
    time_budget_hours: float,
) -> LearningPathPlan:
    """Select and topologically order missing skills respecting prerequisite edges within time_budget_hours.

    prereq_edges: list of (prereq_skill_id, dependent_skill_id) meaning prereq must be learned before dependent.
    """
    spec_map = {s.skill_id: s for s in skills}
    missing = {s.skill_id for s in skills if s.skill_id not in owned_skills}
    prereqs: dict[str, set[str]] = {sid: set() for sid in missing}
    dependents: dict[str, set[str]] = {sid: set() for sid in missing}

    for pre, dep in prereq_edges:
        if dep in missing and pre in missing and pre != dep:
            prereqs[dep].add(pre)
            dependents[pre].add(dep)

    # Compute transitive unlock value density so foundational prerequisites get fair priority.
    def _reachable_bundle(start: str) -> set[str]:
        seen = {start}
        q = deque([start])
        while q:
            cur = q.popleft()
            for nxt in dependents.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        return seen

    selected: list[str] = []
    learned = set(owned_skills)
    used_hours = 0.0
    total_weight = 0.0
    remaining = set(missing)

    while remaining:
        ready = [sid for sid in remaining if prereqs[sid].issubset(learned)]
        if not ready:
            break

        def _score(sid: str) -> tuple[float, str]:
            bundle = _reachable_bundle(sid) & remaining
            bundle_w = sum(spec_map[b].role_weight for b in bundle)
            bundle_h = max(0.5, sum(spec_map[b].est_hours for b in bundle))
            direct_density = spec_map[sid].role_weight / max(0.5, spec_map[sid].est_hours)
            return (0.6 * direct_density + 0.4 * (bundle_w / bundle_h), sid)

        ready.sort(key=_score, reverse=True)
        picked = None
        for cand in ready:
            if used_hours + spec_map[cand].est_hours <= time_budget_hours + 1e-9:
                picked = cand
                break
        if picked is None:
            break

        selected.append(picked)
        learned.add(picked)
        remaining.remove(picked)
        used_hours += spec_map[picked].est_hours
        total_weight += spec_map[picked].role_weight

    return LearningPathPlan(
        ordered_skills=selected,
        total_hours=round(used_hours, 2),
        total_role_weight=round(total_weight, 4),
        skipped_over_budget=sorted(remaining),
    )


@dataclass(frozen=True)
class CandidateRoleMetrics:
    role_id: str
    role_name: str
    required_skills: frozenset[str]
    demand_30d_delta: float
    salary_p50_k: float


@dataclass(frozen=True)
class ParetoRoleRecommendation:
    role_id: str
    role_name: str
    skill_distance: float
    overlap_skills: list[str]
    missing_skills: list[str]
    demand_30d_delta: float
    salary_p50_k: float


def compute_role_transition_pareto(
    owned_skills: set[str],
    candidates: Sequence[CandidateRoleMetrics],
) -> list[ParetoRoleRecommendation]:
    """Compute 3D Pareto-optimal adjacent roles: (min skill_distance, max demand_30d_delta, max salary_p50_k)."""
    scored: list[ParetoRoleRecommendation] = []
    for c in candidates:
        req = set(c.required_skills)
        overlap = sorted(req & owned_skills)
        missing = sorted(req - owned_skills)
        dist = 1.0 - (len(overlap) / len(req)) if req else 1.0
        scored.append(
            ParetoRoleRecommendation(
                role_id=c.role_id,
                role_name=c.role_name,
                skill_distance=round(dist, 4),
                overlap_skills=overlap,
                missing_skills=missing,
                demand_30d_delta=round(c.demand_30d_delta, 4),
                salary_p50_k=round(c.salary_p50_k, 2),
            )
        )

    frontier: list[ParetoRoleRecommendation] = []
    for i, a in enumerate(scored):
        dominated = False
        for j, b in enumerate(scored):
            if i == j:
                continue
            # b dominates a if b is at least as good on all 3 objectives and strictly better on >= 1
            better_or_eq = (
                b.skill_distance <= a.skill_distance
                and b.demand_30d_delta >= a.demand_30d_delta
                and b.salary_p50_k >= a.salary_p50_k
            )
            strictly_better = (
                b.skill_distance < a.skill_distance
                or b.demand_30d_delta > a.demand_30d_delta
                or b.salary_p50_k > a.salary_p50_k
            )
            if better_or_eq and strictly_better:
                dominated = True
                break
        if not dominated:
            frontier.append(a)

    frontier.sort(key=lambda r: (r.skill_distance, -r.demand_30d_delta, -r.salary_p50_k))
    return frontier
