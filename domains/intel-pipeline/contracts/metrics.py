"""Gold layer metrics, public graph view, and MCP response contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


class SkillFrequency(BaseModel):
    skill_id: str
    canonical_name: str
    count: int
    weighted_score: float
    share: float = 0.0


class RegionRoleMetrics(BaseModel):
    region_id: str
    region_name: str
    role_family_id: str
    role_family_name: str
    window_days: int = 30
    snapshot_date: str
    sample_count: int = 0
    salary_sample_count: int = 0
    salary_p25_k: float | None = None
    salary_p50_k: float | None = None
    salary_p75_k: float | None = None
    top_skills: list[SkillFrequency] = Field(default_factory=list)
    sentiment_dist: dict[str, int] = Field(
        default_factory=lambda: {"positive": 0, "neutral": 0, "negative": 0}
    )
    trend_delta: float = 0.0
    computed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GraphEdge(BaseModel):
    subgraph: Literal["job_skill", "career_path", "skill_learning"]
    source_label: str
    source_id: str
    source_name: str
    relation: str
    target_label: str
    target_id: str
    target_name: str
    weight: float = 1.0
    properties: dict[str, Any] = Field(default_factory=dict)


class SkillGraphView(BaseModel):
    anchor_id: str
    anchor_name: str
    subgraph_coverage: list[str] = Field(
        default_factory=lambda: ["job_skill", "career_path", "skill_learning"]
    )
    required_skills: list[GraphEdge] = Field(default_factory=list)
    prerequisites: list[GraphEdge] = Field(default_factory=list)
    career_transitions: list[GraphEdge] = Field(default_factory=list)
    practice_projects: list[GraphEdge] = Field(default_factory=list)


class IntelBrief(BaseModel):
    region_id: str
    region_name: str
    role_family_id: str
    role_family_name: str
    window_days: int
    metrics: RegionRoleMetrics | None = None
    recent_signals: list[dict[str, Any]] = Field(default_factory=list)
    sample_jobs: list[dict[str, Any]] = Field(default_factory=list)
    data_freshness_note: str = ""


class LiveSearchResult(BaseModel):
    status: Literal["ok", "not_configured", "error"]
    provider: str = ""
    query: str
    items: list[dict[str, Any]] = Field(default_factory=list)
    backfilled_docs: int = 0
    detail: str = ""
    required_env: list[str] = Field(default_factory=list)


class PipelineRunSummary(BaseModel):
    pipeline_name: str
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    finished_at: datetime | None = None
    collected_docs: int = 0
    new_bronze_docs: int = 0
    silver_records: int = 0
    gold_snapshots: int = 0
    graph_edges_written: int = 0
    skipped_sources: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
