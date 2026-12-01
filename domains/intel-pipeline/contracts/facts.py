"""Silver layer structured fact contracts."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field


class JobPosting(BaseModel):
    job_id: str
    doc_id: str
    title: str
    company: str = ""
    role_family_id: str = "role_backend"
    role_family_name: str = "后端开发工程师"
    region_id: str = "reg_national"
    region_name: str = "全国"
    salary_min_k: float | None = None  # Monthly salary in RMB 'k' (e.g., 25.0 = 25k/month)
    salary_max_k: float | None = None
    salary_currency: str = "CNY"
    experience_level: str = ""
    stage_tags: list[str] = Field(default_factory=list)  # intern | campus_grad | experienced
    skill_ids: list[str] = Field(default_factory=list)
    skill_names: list[str] = Field(default_factory=list)
    raw_skills: list[str] = Field(default_factory=list)
    summary: str = ""
    source_name: str = ""
    source_url: str
    extractor: Literal["rule", "llm"] = "rule"
    published_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    last_seen_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    expires_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc) + timedelta(days=60))
    status: Literal["active", "expired"] = "active"


class MarketSignal(BaseModel):
    signal_id: str
    doc_id: str
    region_id: str = "reg_national"
    region_name: str = "全国"
    role_family_id: str | None = None
    topic: str
    sentiment: Literal["positive", "neutral", "negative"] = "neutral"
    summary: str
    skill_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.7
    source_name: str = ""
    source_url: str
    extractor: Literal["rule", "llm"] = "rule"
    published_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class LearningProject(BaseModel):
    project_id: str
    doc_id: str
    repo_url: str
    name: str
    description: str = ""
    language: str = ""
    stars: int = 0
    difficulty: Literal["beginner", "intermediate", "advanced"] = "intermediate"
    est_hours: int = 16
    anti_template_score: float = 1.0
    weekend_buildable: bool = False
    skill_ids: list[str] = Field(default_factory=list)
    skill_names: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    source_name: str = "github"
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class BackfillPayload(BaseModel):
    """Sanitized platform feedback or live-search document to backflow into Bronze -> Silver -> Gold."""

    kind: Literal["job_posting", "market_signal", "interview_experience"] = "market_signal"
    title: str
    content: str
    source_url: str
    source_name: str = "platform_feedback"
    region_hint: str = ""
    role_hint: str = ""
    company: str = ""
    salary_min_k: float | None = None
    salary_max_k: float | None = None
    published_at: datetime | None = None
