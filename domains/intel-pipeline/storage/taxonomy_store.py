"""Dynamic taxonomy store: authoritative entities, aliases, candidate discovery & versioned cache."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from contracts.taxonomy import EntityType, TaxonomyCandidate, TaxonomyNode
from storage.database import IntelDatabase


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", value.strip().lower()).strip("_")
    return cleaned or "unknown"


class TaxonomyStore:
    """Manages standard skills, roles, regions, aliases, candidates, and versioned cache."""

    def __init__(self, db: IntelDatabase, seeds_dir: Path | None = None) -> None:
        self.db = db
        self.seeds_dir = seeds_dir or (Path(__file__).resolve().parent / "seeds")
        self._alias_cache_version: int = -1
        self._alias_cache: dict[EntityType, dict[str, str]] = {
            EntityType.SKILL: {},
            EntityType.ROLE: {},
            EntityType.REGION: {},
        }
        self._entity_cache: dict[str, TaxonomyNode] = {}
        self._seed_prerequisites: list[tuple[str, str]] = []
        self._seed_career_paths: list[tuple[str, str, str]] = []
        self._ensure_meta()

    def _ensure_meta(self) -> None:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT version_num FROM taxonomy_meta WHERE meta_key = 'taxonomy_version'"
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO taxonomy_meta (meta_key, version_num, updated_at) VALUES (?, ?, ?)",
                    ("taxonomy_version", 1, _now_iso()),
                )

    def get_version(self) -> int:
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT version_num FROM taxonomy_meta WHERE meta_key = 'taxonomy_version'"
            ).fetchone()
            return int(row["version_num"]) if row else 1

    def bump_version(self) -> int:
        with self.db.connect() as conn:
            conn.execute(
                "UPDATE taxonomy_meta SET version_num = version_num + 1, updated_at = ? WHERE meta_key = 'taxonomy_version'",
                (_now_iso(),),
            )
            row = conn.execute(
                "SELECT version_num FROM taxonomy_meta WHERE meta_key = 'taxonomy_version'"
            ).fetchone()
            new_ver = int(row["version_num"]) if row else 1
        self._alias_cache_version = -1
        return new_ver

    def bootstrap_seeds(self) -> dict[str, int]:
        """Idempotently load skills, roles, and regions YAML seeds into the database."""
        counts = {"skills": 0, "roles": 0, "regions": 0}
        self._seed_prerequisites = []
        self._seed_career_paths = []

        skills_file = self.seeds_dir / "skills.seed.yaml"
        if skills_file.is_file():
            data = yaml.safe_load(skills_file.read_text(encoding="utf-8")) or {}
            for item in data.get("skills", []):
                self.upsert_entity(
                    entity_id=item["skill_id"],
                    entity_type=EntityType.SKILL,
                    canonical_name=item["canonical_name"],
                    category=item.get("category", ""),
                    aliases=item.get("aliases", []),
                    source="seed",
                )
                counts["skills"] += 1
            for pre in data.get("prerequisites", []):
                self._seed_prerequisites.append((pre["skill_id"], pre["requires"]))

        roles_file = self.seeds_dir / "roles.seed.yaml"
        if roles_file.is_file():
            data = yaml.safe_load(roles_file.read_text(encoding="utf-8")) or {}
            for item in data.get("roles", []):
                self.upsert_entity(
                    entity_id=item["role_id"],
                    entity_type=EntityType.ROLE,
                    canonical_name=item["canonical_name"],
                    category=item.get("category", ""),
                    aliases=item.get("aliases", []),
                    source="seed",
                )
                counts["roles"] += 1
            for cp in data.get("career_paths", []):
                self._seed_career_paths.append(
                    (cp["from_role"], cp["to_role"], cp.get("relation", "TRANSFER"))
                )

        regions_file = self.seeds_dir / "regions.seed.yaml"
        if regions_file.is_file():
            data = yaml.safe_load(regions_file.read_text(encoding="utf-8")) or {}
            for item in data.get("regions", []):
                self.upsert_entity(
                    entity_id=item["region_id"],
                    entity_type=EntityType.REGION,
                    canonical_name=item["canonical_name"],
                    category=item.get("tier", ""),
                    aliases=item.get("aliases", []),
                    source="seed",
                )
                counts["regions"] += 1

        self._alias_cache_version = -1
        self._refresh_cache_if_needed()
        return counts

    def seed_prerequisites(self) -> list[tuple[str, str]]:
        if not self._seed_prerequisites:
            skills_file = self.seeds_dir / "skills.seed.yaml"
            if skills_file.is_file():
                data = yaml.safe_load(skills_file.read_text(encoding="utf-8")) or {}
                self._seed_prerequisites = [
                    (pre["skill_id"], pre["requires"]) for pre in data.get("prerequisites", [])
                ]
        return list(self._seed_prerequisites)

    def seed_career_paths(self) -> list[tuple[str, str, str]]:
        if not self._seed_career_paths:
            roles_file = self.seeds_dir / "roles.seed.yaml"
            if roles_file.is_file():
                data = yaml.safe_load(roles_file.read_text(encoding="utf-8")) or {}
                self._seed_career_paths = [
                    (cp["from_role"], cp["to_role"], cp.get("relation", "TRANSFER"))
                    for cp in data.get("career_paths", [])
                ]
        return list(self._seed_career_paths)

    def upsert_entity(
        self,
        *,
        entity_id: str,
        entity_type: EntityType,
        canonical_name: str,
        category: str = "",
        aliases: list[str] | None = None,
        source: str = "manual",
    ) -> TaxonomyNode:
        now = _now_iso()
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO std_entities (entity_id, entity_type, canonical_name, category, status, updated_at)
                VALUES (?, ?, ?, ?, 'active', ?)
                ON CONFLICT(entity_id) DO UPDATE SET
                    canonical_name = excluded.canonical_name,
                    category = CASE WHEN excluded.category != '' THEN excluded.category ELSE std_entities.category END,
                    status = 'active',
                    updated_at = excluded.updated_at
                """,
                (entity_id, entity_type.value, canonical_name, category, now),
            )
            all_aliases = {canonical_name.strip().lower()}
            for alias in aliases or []:
                norm = alias.strip().lower()
                if norm:
                    all_aliases.add(norm)
            for alias_lower in all_aliases:
                conn.execute(
                    """
                    INSERT INTO std_aliases (entity_type, alias_lower, entity_id, source)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(entity_type, alias_lower) DO UPDATE SET
                        entity_id = excluded.entity_id,
                        source = excluded.source
                    """,
                    (entity_type.value, alias_lower, entity_id, source),
                )
        self._alias_cache_version = -1
        return TaxonomyNode(
            entity_id=entity_id,
            entity_type=entity_type,
            canonical_name=canonical_name,
            category=category,
            aliases=sorted(all_aliases),
        )

    def _refresh_cache_if_needed(self) -> None:
        current = self.get_version()
        if current == self._alias_cache_version and self._entity_cache:
            return
        alias_map: dict[EntityType, dict[str, str]] = {
            EntityType.SKILL: {},
            EntityType.ROLE: {},
            EntityType.REGION: {},
        }
        entities: dict[str, TaxonomyNode] = {}
        with self.db.connect() as conn:
            for row in conn.execute("SELECT * FROM std_entities WHERE status = 'active'"):
                etype = EntityType(row["entity_type"])
                entities[row["entity_id"]] = TaxonomyNode(
                    entity_id=row["entity_id"],
                    entity_type=etype,
                    canonical_name=row["canonical_name"],
                    category=row["category"],
                    status=row["status"],
                    merged_into_id=row["merged_into_id"],
                    aliases=[],
                    updated_at=datetime.fromisoformat(row["updated_at"]),
                )
            for row in conn.execute("SELECT * FROM std_aliases"):
                etype = EntityType(row["entity_type"])
                eid = row["entity_id"]
                if eid in entities:
                    alias_map[etype][row["alias_lower"]] = eid
                    entities[eid].aliases.append(row["alias_lower"])
        self._alias_cache = alias_map
        self._entity_cache = entities
        self._alias_cache_version = current

    def alias_map(self, entity_type: EntityType) -> dict[str, str]:
        self._refresh_cache_if_needed()
        return dict(self._alias_cache[entity_type])

    def get_entity(self, entity_id: str) -> TaxonomyNode | None:
        self._refresh_cache_if_needed()
        return self._entity_cache.get(entity_id)

    def list_entities(self, entity_type: EntityType | None = None) -> list[TaxonomyNode]:
        self._refresh_cache_if_needed()
        if entity_type is None:
            return list(self._entity_cache.values())
        return [n for n in self._entity_cache.values() if n.entity_type == entity_type]

    def resolve_alias(self, entity_type: EntityType, raw_term: str) -> TaxonomyNode | None:
        self._refresh_cache_if_needed()
        key = raw_term.strip().lower()
        if not key:
            return None
        eid = self._alias_cache[entity_type].get(key)
        if eid:
            return self._entity_cache.get(eid)
        return None

    def record_candidate(
        self,
        *,
        entity_type: EntityType,
        term: str,
        source_name: str = "",
        context_snippet: str = "",
    ) -> TaxonomyCandidate | None:
        cleaned = term.strip()
        term_lower = cleaned.lower()
        if len(term_lower) < 2 or len(term_lower) > 64:
            return None
        # Skip already known aliases
        if self.resolve_alias(entity_type, cleaned) is not None:
            return None

        now = _now_iso()
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM taxonomy_candidates WHERE entity_type = ? AND term_lower = ?",
                (entity_type.value, term_lower),
            ).fetchone()
            if row is None:
                sources = [source_name] if source_name else []
                contexts = [context_snippet[:160]] if context_snippet else []
                conn.execute(
                    """
                    INSERT INTO taxonomy_candidates
                        (entity_type, term_lower, display_term, hit_count, distinct_sources_json, sample_contexts_json, status, updated_at)
                    VALUES (?, ?, ?, 1, ?, ?, 'pending', ?)
                    """,
                    (
                        entity_type.value,
                        term_lower,
                        cleaned,
                        json.dumps(sources, ensure_ascii=False),
                        json.dumps(contexts, ensure_ascii=False),
                        now,
                    ),
                )
                return TaxonomyCandidate(
                    term_lower=term_lower,
                    display_term=cleaned,
                    entity_type=entity_type,
                    hit_count=1,
                    distinct_sources=sources,
                    sample_contexts=contexts,
                )

            if row["status"] == "rejected":
                return None

            sources = json.loads(row["distinct_sources_json"] or "[]")
            if source_name and source_name not in sources:
                sources.append(source_name)
            contexts = json.loads(row["sample_contexts_json"] or "[]")
            if context_snippet and len(contexts) < 5:
                snippet = context_snippet[:160]
                if snippet not in contexts:
                    contexts.append(snippet)
            new_hits = int(row["hit_count"]) + 1
            conn.execute(
                """
                UPDATE taxonomy_candidates
                SET hit_count = ?, distinct_sources_json = ?, sample_contexts_json = ?, updated_at = ?
                WHERE entity_type = ? AND term_lower = ?
                """,
                (
                    new_hits,
                    json.dumps(sources, ensure_ascii=False),
                    json.dumps(contexts, ensure_ascii=False),
                    now,
                    entity_type.value,
                    term_lower,
                ),
            )
            return TaxonomyCandidate(
                term_lower=term_lower,
                display_term=row["display_term"],
                entity_type=entity_type,
                hit_count=new_hits,
                distinct_sources=sources,
                sample_contexts=contexts,
                status=row["status"],
                target_entity_id=row["target_entity_id"],
            )

    def list_candidates(
        self,
        *,
        entity_type: EntityType | None = None,
        status: str = "pending",
        min_hits: int = 1,
        limit: int = 50,
    ) -> list[TaxonomyCandidate]:
        clauses = ["status = ?", "hit_count >= ?"]
        params: list[Any] = [status, min_hits]
        if entity_type is not None:
            clauses.append("entity_type = ?")
            params.append(entity_type.value)
        sql = (
            "SELECT * FROM taxonomy_candidates WHERE "
            + " AND ".join(clauses)
            + " ORDER BY hit_count DESC, updated_at DESC LIMIT ?"
        )
        params.append(limit)
        with self.db.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            TaxonomyCandidate(
                term_lower=r["term_lower"],
                display_term=r["display_term"],
                entity_type=EntityType(r["entity_type"]),
                hit_count=int(r["hit_count"]),
                distinct_sources=json.loads(r["distinct_sources_json"] or "[]"),
                sample_contexts=json.loads(r["sample_contexts_json"] or "[]"),
                status=r["status"],
                target_entity_id=r["target_entity_id"],
                updated_at=datetime.fromisoformat(r["updated_at"]),
            )
            for r in rows
        ]

    def promote_candidate(
        self,
        *,
        entity_type: EntityType,
        term: str,
        canonical_name: str | None = None,
        category: str = "discovered",
    ) -> tuple[TaxonomyNode, int]:
        """Promote a pending candidate term into an authoritative taxonomy entity and bump version."""
        term_lower = term.strip().lower()
        name = canonical_name or term.strip()
        prefix = {"skill": "skill", "role": "role", "region": "reg"}[entity_type.value]
        entity_id = f"{prefix}_{_slugify(name)}"
        node = self.upsert_entity(
            entity_id=entity_id,
            entity_type=entity_type,
            canonical_name=name,
            category=category,
            aliases=[term_lower, name.lower()],
            source="promoted",
        )
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE taxonomy_candidates
                SET status = 'approved', target_entity_id = ?, updated_at = ?
                WHERE entity_type = ? AND term_lower = ?
                """,
                (entity_id, _now_iso(), entity_type.value, term_lower),
            )
        new_ver = self.bump_version()
        return node, new_ver

    def merge_candidate(
        self,
        *,
        entity_type: EntityType,
        term: str,
        target_entity_id: str,
    ) -> int:
        """Merge a pending candidate term as an alias of an existing entity and bump version."""
        term_lower = term.strip().lower()
        if self.get_entity(target_entity_id) is None:
            raise ValueError(f"Unknown target_entity_id: {target_entity_id}")
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO std_aliases (entity_type, alias_lower, entity_id, source)
                VALUES (?, ?, ?, 'merged')
                ON CONFLICT(entity_type, alias_lower) DO UPDATE SET
                    entity_id = excluded.entity_id,
                    source = 'merged'
                """,
                (entity_type.value, term_lower, target_entity_id),
            )
            conn.execute(
                """
                UPDATE taxonomy_candidates
                SET status = 'merged', target_entity_id = ?, updated_at = ?
                WHERE entity_type = ? AND term_lower = ?
                """,
                (target_entity_id, _now_iso(), entity_type.value, term_lower),
            )
        return self.bump_version()

    def reject_candidate(self, *, entity_type: EntityType, term: str) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE taxonomy_candidates
                SET status = 'rejected', updated_at = ?
                WHERE entity_type = ? AND term_lower = ?
                """,
                (_now_iso(), entity_type.value, term.strip().lower()),
            )
