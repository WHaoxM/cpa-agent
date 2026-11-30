"""Bronze layer source & raw document contracts."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field


class SourceType(str, Enum):
    TENCENT_CAREERS = "tencent_careers"
    ASHBY_ATS = "ashby_ats"
    GREENHOUSE_ATS = "greenhouse_ats"
    REMOTIVE_JOBS = "remotive_jobs"
    GITHUB_PROJECT = "github_project"
    ESCO_TAXONOMY = "esco_taxonomy"
    RSS_FEED = "rss_feed"
    RSSHUB_FEED = "rsshub_feed"
    TRENDRADAR_MCP = "trendradar_mcp"
    LIVE_WEB_SEARCH = "live_web_search"
    PLATFORM_FEEDBACK = "platform_feedback"


class SourceSpec(BaseModel):
    source_id: str
    source_type: SourceType
    label: str
    enabled: bool = True
    requires_env: list[str] = Field(default_factory=list)
    config: dict[str, Any] = Field(default_factory=dict)


class RawDocument(BaseModel):
    doc_id: str = ""
    source_type: SourceType
    source_name: str = ""
    url: str
    title: str = ""
    raw_text: str
    raw_payload: dict[str, Any] = Field(default_factory=dict)
    content_sha256: str = ""
    published_at: datetime | None = None
    fetched_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    extract_status: Literal["pending", "extracted", "failed", "skipped"] = "pending"

    def ensure_identity(self) -> "RawDocument":
        if not self.content_sha256:
            digest_input = f"{self.source_type.value}|{self.url}|{self.raw_text}".encode("utf-8")
            self.content_sha256 = hashlib.sha256(digest_input).hexdigest()
        if not self.doc_id:
            self.doc_id = f"doc_{self.content_sha256[:16]}"
        return self
