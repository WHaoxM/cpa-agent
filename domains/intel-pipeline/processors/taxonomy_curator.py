"""Taxonomy curator for promoting, merging, or rejecting discovered candidate terms."""

from __future__ import annotations

from typing import Literal

from contracts.taxonomy import EntityType, TaxonomyCandidate, TaxonomyNode
from storage.taxonomy_store import TaxonomyStore


class TaxonomyCurator:
    def __init__(self, store: TaxonomyStore) -> None:
        self.store = store

    def list_pending(self, *, min_hits: int = 1, limit: int = 50) -> list[TaxonomyCandidate]:
        return self.store.list_candidates(status="pending", min_hits=min_hits, limit=limit)

    def decide(
        self,
        *,
        entity_type: EntityType,
        term: str,
        action: Literal["promote", "merge", "reject"],
        canonical_name: str | None = None,
        category: str = "discovered",
        target_entity_id: str | None = None,
    ) -> dict[str, object]:
        if action == "promote":
            node, version = self.store.promote_candidate(
                entity_type=entity_type,
                term=term,
                canonical_name=canonical_name,
                category=category,
            )
            return {
                "action": "promoted",
                "entity": node.model_dump(mode="json"),
                "taxonomy_version": version,
            }
        if action == "merge":
            if not target_entity_id:
                raise ValueError("target_entity_id is required when action='merge'")
            version = self.store.merge_candidate(
                entity_type=entity_type,
                term=term,
                target_entity_id=target_entity_id,
            )
            return {
                "action": "merged",
                "term": term,
                "target_entity_id": target_entity_id,
                "taxonomy_version": version,
            }
        self.store.reject_candidate(entity_type=entity_type, term=term)
        return {"action": "rejected", "term": term, "taxonomy_version": self.store.get_version()}

    def ingest_esco_skills(self, titles: list[str]) -> list[TaxonomyNode]:
        """Record ESCO skill names as candidates or enrich existing skills."""
        recorded: list[TaxonomyNode] = []
        for title in titles:
            clean = title.strip()
            if not clean:
                continue
            existing = self.store.resolve_alias(EntityType.SKILL, clean)
            if existing is not None:
                recorded.append(existing)
            else:
                self.store.record_candidate(
                    entity_type=EntityType.SKILL,
                    term=clean,
                    source_name="esco_taxonomy",
                    context_snippet=f"EU ESCO official skill: {clean}",
                )
        return recorded
