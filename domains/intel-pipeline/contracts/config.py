"""Runtime configuration & honest capability status reporting."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

_PLACEHOLDER_PREFIXES = ("your_", "replace_", "placeholder", "<", "changeme")


def _clean_env(name: str, default: str = "") -> str:
    raw = os.environ.get(name, default).strip()
    if not raw:
        return ""
    lowered = raw.lower()
    if any(lowered.startswith(prefix) for prefix in _PLACEHOLDER_PREFIXES):
        return ""
    return raw


def load_dotenv_if_present(env_path: Path | None = None) -> None:
    """Minimal dependency-free .env loader that never overrides existing env vars."""
    target = env_path or (Path(__file__).resolve().parent.parent / ".env")
    if not target.is_file():
        return
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


class CapabilityStatus(BaseModel):
    name: str
    category: Literal["storage", "collector", "sidecar", "search", "extractor"]
    status: Literal["ready", "not_configured", "fallback"]
    detail: str
    required_env: list[str] = Field(default_factory=list)


class IntelConfig(BaseModel):
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".intel-pipeline" / "data")
    sources_config_path: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parent.parent / "configs" / "sources.yaml"
    )

    # Storage & infra (optional; defaults to SQLite when empty)
    database_url: str = ""
    redis_url: str = ""
    neo4j_uri: str = ""
    neo4j_user: str = "neo4j"
    neo4j_password: str = ""

    # Optional external sidecars
    rsshub_base_url: str = ""
    trendradar_mcp_url: str = ""

    # Optional external API keys
    github_token: str = ""
    bocha_api_key: str = ""
    tavily_api_key: str = ""

    # Optional LLM extraction model
    extract_base_url: str = ""
    extract_api_key: str = ""
    extract_model: str = "deepseek-chat"

    # Pipeline defaults
    job_expiry_days: int = 60
    http_timeout_seconds: float = 15.0

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "IntelConfig":
        load_dotenv_if_present(env_path)
        raw_dir = _clean_env("INTEL_DATA_DIR")
        data_dir = Path(raw_dir).expanduser() if raw_dir else (Path.home() / ".intel-pipeline" / "data")
        return cls(
            data_dir=data_dir,
            database_url=_clean_env("INTEL_DATABASE_URL"),
            redis_url=_clean_env("INTEL_REDIS_URL"),
            neo4j_uri=_clean_env("INTEL_NEO4J_URI"),
            neo4j_user=_clean_env("INTEL_NEO4J_USER", "neo4j") or "neo4j",
            neo4j_password=_clean_env("INTEL_NEO4J_PASSWORD"),
            rsshub_base_url=_clean_env("RSSHUB_BASE_URL").rstrip("/"),
            trendradar_mcp_url=_clean_env("TRENDRADAR_MCP_URL"),
            github_token=_clean_env("GITHUB_TOKEN"),
            bocha_api_key=_clean_env("BOCHA_API_KEY"),
            tavily_api_key=_clean_env("TAVILY_API_KEY"),
            extract_base_url=_clean_env("INTEL_EXTRACT_BASE_URL").rstrip("/"),
            extract_api_key=_clean_env("INTEL_EXTRACT_API_KEY"),
            extract_model=_clean_env("INTEL_EXTRACT_MODEL", "deepseek-chat") or "deepseek-chat",
        )

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "intel_pipeline.sqlite3"

    def capability_matrix(self) -> list[CapabilityStatus]:
        """Return an honest runtime capability matrix distinguishing live vs placeholder services."""
        caps: list[CapabilityStatus] = [
            CapabilityStatus(
                name="relational_store",
                category="storage",
                status="ready" if self.database_url else "fallback",
                detail=(
                    f"External DB configured ({self.database_url.split('://', 1)[0]})"
                    if self.database_url
                    else f"Local SQLite fallback ({self.sqlite_path})"
                ),
                required_env=["INTEL_DATABASE_URL"],
            ),
            CapabilityStatus(
                name="redis_cache",
                category="storage",
                status="ready" if self.redis_url else "fallback",
                detail="Redis configured" if self.redis_url else "In-memory versioned taxonomy cache",
                required_env=["INTEL_REDIS_URL"],
            ),
            CapabilityStatus(
                name="neo4j_public_graph",
                category="storage",
                status="ready" if (self.neo4j_uri and self.neo4j_password) else "fallback",
                detail=(
                    f"Neo4j configured ({self.neo4j_uri})"
                    if (self.neo4j_uri and self.neo4j_password)
                    else "Local SQLite public graph projection (subgraphs 1/2/3)"
                ),
                required_env=["INTEL_NEO4J_URI", "INTEL_NEO4J_PASSWORD"],
            ),
            CapabilityStatus(
                name="zero_key_job_collectors",
                category="collector",
                status="ready",
                detail="Tencent Careers + Ashby + Greenhouse + Remotive (live public JSON APIs)",
                required_env=[],
            ),
            CapabilityStatus(
                name="github_projects",
                category="collector",
                status="ready",
                detail=(
                    "GitHub Search API (authenticated 5000 req/hr)"
                    if self.github_token
                    else "GitHub Search API (public 60 req/hr; set GITHUB_TOKEN for higher quota)"
                ),
                required_env=[],
            ),
            CapabilityStatus(
                name="esco_taxonomy_api",
                category="collector",
                status="ready",
                detail="EU ESCO official occupation & skill ontology API (zero-key)",
                required_env=[],
            ),
            CapabilityStatus(
                name="public_rss_feeds",
                category="collector",
                status="ready",
                detail="V2EX / HN / RuanYifeng native RSS/Atom feeds (zero-key)",
                required_env=[],
            ),
            CapabilityStatus(
                name="rsshub_sidecar",
                category="sidecar",
                status="ready" if self.rsshub_base_url else "not_configured",
                detail=(
                    f"RSSHub sidecar ({self.rsshub_base_url})"
                    if self.rsshub_base_url
                    else "Placeholder — start docker-compose.intel.yml & set RSSHUB_BASE_URL"
                ),
                required_env=["RSSHUB_BASE_URL"],
            ),
            CapabilityStatus(
                name="trendradar_sidecar",
                category="sidecar",
                status="ready" if self.trendradar_mcp_url else "not_configured",
                detail=(
                    f"TrendRadar MCP sidecar ({self.trendradar_mcp_url})"
                    if self.trendradar_mcp_url
                    else "Placeholder — start docker-compose.intel.yml & set TRENDRADAR_MCP_URL"
                ),
                required_env=["TRENDRADAR_MCP_URL"],
            ),
            CapabilityStatus(
                name="live_web_search",
                category="search",
                status="ready" if (self.bocha_api_key or self.tavily_api_key) else "not_configured",
                detail=(
                    "Configured providers: "
                    + ", ".join(
                        p
                        for p, k in (("bocha", self.bocha_api_key), ("tavily", self.tavily_api_key))
                        if k
                    )
                    if (self.bocha_api_key or self.tavily_api_key)
                    else "Placeholder — set BOCHA_API_KEY or TAVILY_API_KEY to enable live web search"
                ),
                required_env=["BOCHA_API_KEY", "TAVILY_API_KEY"],
            ),
            CapabilityStatus(
                name="llm_fact_extractor",
                category="extractor",
                status="ready" if (self.extract_base_url and self.extract_api_key) else "fallback",
                detail=(
                    f"LLM extractor ({self.extract_model})"
                    if (self.extract_base_url and self.extract_api_key)
                    else "Deterministic rule-based extractor (set INTEL_EXTRACT_BASE_URL & INTEL_EXTRACT_API_KEY for LLM mode)"
                ),
                required_env=["INTEL_EXTRACT_BASE_URL", "INTEL_EXTRACT_API_KEY"],
            ),
        ]
        return caps
