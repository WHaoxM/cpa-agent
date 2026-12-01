"""Dynamic taxonomy & new-term candidate discovery contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class EntityType(str, Enum):
    SKILL = "skill"
    ROLE = "role"
    REGION = "region"


class TaxonomyNode(BaseModel):
    entity_id: str
    entity_type: EntityType
    canonical_name: str
    category: str = ""
    status: Literal["active", "merged", "deprecated"] = "active"
    merged_into_id: str | None = None
    aliases: list[str] = Field(default_factory=list)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TaxonomyCandidate(BaseModel):
    term_lower: str
    display_term: str
    entity_type: EntityType
    hit_count: int = 1
    distinct_sources: list[str] = Field(default_factory=list)
    sample_contexts: list[str] = Field(default_factory=list)
    status: Literal["pending", "approved", "merged", "rejected"] = "pending"
    target_entity_id: str | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class NormalizationResult(BaseModel):
    raw_terms: list[str] = Field(default_factory=list)
    matched_ids: list[str] = Field(default_factory=list)
    matched_names: list[str] = Field(default_factory=list)
    unmatched_terms: list[str] = Field(default_factory=list)
    taxonomy_version: int = 1
