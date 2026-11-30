"""Dynamic query planner — generates collection queries from data gaps, taxonomy, and rising candidates."""

from __future__ import annotations

from dataclasses import dataclass, field

from contracts.taxonomy import EntityType
from storage.target_store import TargetStore
from storage.taxonomy_store import TaxonomyStore


@dataclass
class QueryPlan:
    queries: list[str] = field(default_factory=list)
    consumed_target_ids: list[str] = field(default_factory=list)


class QueryPlanner:
    """Eliminates static hardcoded keywords by deriving collection queries dynamically."""

    def __init__(self, taxonomy: TaxonomyStore, targets: TargetStore) -> None:
        self.taxonomy = taxonomy
        self.targets = targets

    def plan_job_gap_keywords(self, *, limit: int = 3) -> QueryPlan:
        plan = QueryPlan()
        seen: set[str] = set()

        # 1. Prioritize real user/Agent data gaps first
        for tgt in self.targets.list_pending(target_type="job", limit=limit):
            term = tgt.query_term.strip()
            if term and term.lower() not in seen:
                seen.add(term.lower())
                plan.queries.append(term)
                plan.consumed_target_ids.append(tgt.target_id)
            if len(plan.queries) >= limit:
                return plan

        # 2. Fill remaining budget with rising new-term candidates (hit_count >= 2)
        for cand in self.taxonomy.list_candidates(status="pending", min_hits=2, limit=limit):
            if cand.display_term.lower() not in seen:
                seen.add(cand.display_term.lower())
                plan.queries.append(cand.display_term)
            if len(plan.queries) >= limit:
                break
        return plan

    def plan_github_project_queries(self, *, max_queries: int = 5) -> QueryPlan:
        plan = QueryPlan()
        seen_terms: set[str] = set()

        def _add(term: str, *, suffix: str = "stars:>200") -> None:
            key = term.strip().lower()
            if not key or key in seen_terms or len(plan.queries) >= max_queries:
                return
            seen_terms.add(key)
            plan.queries.append(f"{term.strip()} {suffix}")

        # 1. Data-gap project requests from Agent/users
        for tgt in self.targets.list_pending(target_type="project", limit=max_queries):
            _add(tgt.query_term, suffix="tutorial OR template stars:>100")
            plan.consumed_target_ids.append(tgt.target_id)

        # 2. Rising candidates (multi-source emerging tech like vLLM / SGLang)
        for cand in self.taxonomy.list_candidates(
            entity_type=EntityType.SKILL, status="pending", min_hits=2, limit=2
        ):
            if cand.display_term.isascii():
                _add(cand.display_term, suffix="stars:>100")

        # 3. Authoritative taxonomy skills (dynamic rotation across active skills)
        for node in self.taxonomy.list_entities(EntityType.SKILL):
            if len(plan.queries) >= max_queries:
                break
            if node.category in ("ai_ml", "backend_framework", "frontend_framework", "infrastructure"):
                _add(node.canonical_name, suffix="project OR tutorial stars:>300")

        return plan

    def plan_sentiment_topics(self, *, max_topics: int = 5) -> QueryPlan:
        plan = QueryPlan()
        seen: set[str] = set()

        # 1. Data-gap slices (e.g. region + role queried by users)
        for tgt in self.targets.list_pending(target_type="sentiment", limit=max_topics):
            topic = f"{tgt.region_hint} {tgt.query_term}".strip()
            if topic and topic.lower() not in seen:
                seen.add(topic.lower())
                plan.queries.append(topic)
                plan.consumed_target_ids.append(tgt.target_id)

        # 2. Active role families from authoritative taxonomy
        for role in self.taxonomy.list_entities(EntityType.ROLE):
            if len(plan.queries) >= max_topics:
                break
            if role.canonical_name.lower() not in seen:
                seen.add(role.canonical_name.lower())
                plan.queries.append(role.canonical_name)

        return plan

    def plan_esco_queries(self, *, max_queries: int = 5) -> QueryPlan:
        plan = QueryPlan()
        seen: set[str] = set()

        for cand in self.taxonomy.list_candidates(
            entity_type=EntityType.SKILL, status="pending", min_hits=2, limit=max_queries
        ):
            if cand.display_term.isascii() and cand.term_lower not in seen:
                seen.add(cand.term_lower)
                plan.queries.append(cand.display_term)

        for node in self.taxonomy.list_entities(EntityType.SKILL):
            if len(plan.queries) >= max_queries:
                break
            if node.canonical_name.isascii() and node.canonical_name.lower() not in seen:
                seen.add(node.canonical_name.lower())
                plan.queries.append(node.canonical_name)

        return plan
