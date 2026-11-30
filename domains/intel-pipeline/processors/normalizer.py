"""Taxonomy normalizer with automatic new-term candidate discovery."""

from __future__ import annotations

import re

from contracts.taxonomy import EntityType, NormalizationResult, TaxonomyNode
from storage.taxonomy_store import TaxonomyStore

# Matches plausible emerging tech tokens (e.g., vLLM, SGLang, DeepSeek-R1, DuckDB, FastMCP)
_TECH_TOKEN_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9+#.-]{2,24}\b")
_STOP_WORDS = {
    "the", "and", "for", "with", "from", "that", "this", "have", "will", "your", "our", "are",
    "you", "not", "all", "can", "use", "using", "used", "work", "team", "role", "job", "jobs",
    "engineer", "senior", "staff", "lead", "manager", "developer", "remote", "company", "location",
    "department", "tags", "http", "https", "www", "com", "org", "html", "full", "time", "part",
    "experience", "years", "skills", "building", "build", "design", "system", "systems", "data",
    "product", "software", "platform", "service", "services", "code", "new", "more", "about",
    "into", "over", "also", "such", "well", "high", "large", "scale", "open", "source", "based",
}


class TaxonomyNormalizer:
    def __init__(self, store: TaxonomyStore) -> None:
        self.store = store

    def normalize_skills(
        self,
        *,
        text: str = "",
        explicit_terms: list[str] | None = None,
        source_name: str = "",
        record_candidates: bool = True,
    ) -> NormalizationResult:
        aliases = self.store.alias_map(EntityType.SKILL)
        matched_ids: list[str] = []
        matched_set: set[str] = set()
        unmatched: list[str] = []
        raw_terms = list(explicit_terms or [])

        # 1. Explicit terms (tags, parsed bullet keywords)
        for term in raw_terms:
            clean = term.strip()
            if not clean:
                continue
            node = self.store.resolve_alias(EntityType.SKILL, clean)
            if node is not None:
                if node.entity_id not in matched_set:
                    matched_set.add(node.entity_id)
                    matched_ids.append(node.entity_id)
            else:
                if clean.lower() not in _STOP_WORDS and len(clean) >= 2:
                    unmatched.append(clean)
                    if record_candidates:
                        self.store.record_candidate(
                            entity_type=EntityType.SKILL,
                            term=clean,
                            source_name=source_name,
                            context_snippet=text[:140],
                        )

        # 2. Substring / word-boundary scan of full text against known skill aliases
        lowered = text.lower()
        for alias_lower, entity_id in aliases.items():
            if entity_id in matched_set:
                continue
            if _alias_in_text(alias_lower, lowered):
                matched_set.add(entity_id)
                matched_ids.append(entity_id)

        # 3. Opportunistic discovery of capitalized/camelCase emerging tech terms in text
        if record_candidates and text:
            for token in _TECH_TOKEN_RE.findall(text):
                low = token.lower()
                if low in _STOP_WORDS or low in aliases:
                    continue
                # Only capture distinctive tech-like tokens (mixed case, digits, or acronyms)
                if any(c.isdigit() for c in token) or (
                    any(c.isupper() for c in token[1:]) and any(c.islower() for c in token)
                ):
                    if token not in unmatched:
                        unmatched.append(token)
                        self.store.record_candidate(
                            entity_type=EntityType.SKILL,
                            term=token,
                            source_name=source_name,
                            context_snippet=text[:140],
                        )

        matched_names = [
            (self.store.get_entity(eid).canonical_name if self.store.get_entity(eid) else eid)
            for eid in matched_ids
        ]
        return NormalizationResult(
            raw_terms=raw_terms,
            matched_ids=matched_ids,
            matched_names=matched_names,
            unmatched_terms=unmatched[:15],
            taxonomy_version=self.store.get_version(),
        )

    def normalize_role(self, text: str, *, default_id: str = "role_backend") -> TaxonomyNode:
        direct = self.store.resolve_alias(EntityType.ROLE, text)
        if direct is not None:
            return direct
        lowered = text.lower().strip()
        best_eid: str | None = None
        best_score = -1
        for alias_lower, eid in self.store.alias_map(EntityType.ROLE).items():
            if not _alias_in_text(alias_lower, lowered):
                continue
            pos = lowered.find(alias_lower)
            score = len(alias_lower) + (6 if pos == 0 else 0)
            if score > best_score:
                best_score = score
                best_eid = eid
        if best_eid is not None:
            node = self.store.get_entity(best_eid)
            if node is not None:
                return node
        fallback = self.store.get_entity(default_id)
        if fallback is not None:
            return fallback
        return TaxonomyNode(entity_id=default_id, entity_type=EntityType.ROLE, canonical_name="后端开发工程师")

    def normalize_region(self, text: str, *, default_id: str = "reg_national") -> TaxonomyNode:
        direct = self.store.resolve_alias(EntityType.REGION, text)
        if direct is not None:
            return direct
        lowered = text.lower()
        aliases = sorted(self.store.alias_map(EntityType.REGION).items(), key=lambda kv: len(kv[0]), reverse=True)
        for alias_lower, eid in aliases:
            if _alias_in_text(alias_lower, lowered):
                node = self.store.get_entity(eid)
                if node is not None:
                    return node
        fallback = self.store.get_entity(default_id)
        if fallback is not None:
            return fallback
        return TaxonomyNode(entity_id=default_id, entity_type=EntityType.REGION, canonical_name="全国")


def _alias_in_text(alias_lower: str, text_lower: str) -> bool:
    if not alias_lower or not text_lower:
        return False
    # ASCII short tokens require word boundaries so "go" doesn't match "google" or "good"
    if alias_lower.isascii() and alias_lower.isalnum():
        return re.search(rf"(?<![a-z0-9]){re.escape(alias_lower)}(?![a-z0-9])", text_lower) is not None
    return alias_lower in text_lower
