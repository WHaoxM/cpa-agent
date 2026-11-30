"""L0 Contracts — pure Pydantic schemas & config models (zero internal dependencies)."""

from contracts.config import CapabilityStatus, IntelConfig
from contracts.facts import (
    BackfillPayload,
    JobPosting,
    LearningProject,
    MarketSignal,
)
from contracts.metrics import (
    GraphEdge,
    IntelBrief,
    LiveSearchResult,
    PipelineRunSummary,
    RegionRoleMetrics,
    SkillFrequency,
    SkillGraphView,
)
from contracts.source import CollectionTarget, RawDocument, SourceSpec, SourceType
from contracts.taxonomy import (
    EntityType,
    NormalizationResult,
    TaxonomyCandidate,
    TaxonomyNode,
)

__all__ = [
    "CapabilityStatus",
    "IntelConfig",
    "SourceType",
    "SourceSpec",
    "RawDocument",
    "CollectionTarget",
    "EntityType",
    "TaxonomyNode",
    "TaxonomyCandidate",
    "NormalizationResult",
    "JobPosting",
    "MarketSignal",
    "LearningProject",
    "BackfillPayload",
    "SkillFrequency",
    "RegionRoleMetrics",
    "GraphEdge",
    "SkillGraphView",
    "IntelBrief",
    "LiveSearchResult",
    "PipelineRunSummary",
]
