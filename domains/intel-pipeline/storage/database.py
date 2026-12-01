"""Thin relational database bootstrapper (SQLite zero-dep default, MySQL-ready schema)."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from urllib.parse import urlparse

from contracts.config import IntelConfig

_SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS std_entities (
    entity_id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    merged_into_id TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_std_entities_type ON std_entities(entity_type, status);

CREATE TABLE IF NOT EXISTS std_aliases (
    entity_type TEXT NOT NULL,
    alias_lower TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'seed',
    PRIMARY KEY (entity_type, alias_lower)
);

CREATE TABLE IF NOT EXISTS taxonomy_candidates (
    entity_type TEXT NOT NULL,
    term_lower TEXT NOT NULL,
    display_term TEXT NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 1,
    distinct_sources_json TEXT NOT NULL DEFAULT '[]',
    sample_contexts_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    target_entity_id TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (entity_type, term_lower)
);

CREATE TABLE IF NOT EXISTS taxonomy_meta (
    meta_key TEXT PRIMARY KEY,
    version_num INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS intel_raw_documents (
    doc_id TEXT PRIMARY KEY,
    source_type TEXT NOT NULL,
    source_name TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    raw_text TEXT NOT NULL,
    raw_payload_json TEXT NOT NULL DEFAULT '{}',
    content_sha256 TEXT NOT NULL UNIQUE,
    published_at TEXT,
    fetched_at TEXT NOT NULL,
    extract_status TEXT NOT NULL DEFAULT 'pending'
);

CREATE INDEX IF NOT EXISTS idx_bronze_source_fetched ON intel_raw_documents(source_type, fetched_at);

CREATE TABLE IF NOT EXISTS intel_job_postings (
    job_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    title TEXT NOT NULL,
    company TEXT NOT NULL DEFAULT '',
    role_family_id TEXT NOT NULL,
    role_family_name TEXT NOT NULL,
    region_id TEXT NOT NULL,
    region_name TEXT NOT NULL,
    salary_min_k REAL,
    salary_max_k REAL,
    salary_currency TEXT NOT NULL DEFAULT 'CNY',
    experience_level TEXT NOT NULL DEFAULT '',
    skill_ids_json TEXT NOT NULL DEFAULT '[]',
    skill_names_json TEXT NOT NULL DEFAULT '[]',
    raw_skills_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    source_name TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL,
    extractor TEXT NOT NULL DEFAULT 'rule',
    published_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);

CREATE INDEX IF NOT EXISTS idx_jobs_region_role ON intel_job_postings(region_id, role_family_id, status);
CREATE INDEX IF NOT EXISTS idx_jobs_expires ON intel_job_postings(status, expires_at);

CREATE TABLE IF NOT EXISTS intel_market_signals (
    signal_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    region_id TEXT NOT NULL,
    region_name TEXT NOT NULL,
    role_family_id TEXT,
    topic TEXT NOT NULL,
    sentiment TEXT NOT NULL DEFAULT 'neutral',
    summary TEXT NOT NULL,
    skill_ids_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0.7,
    source_name TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL,
    extractor TEXT NOT NULL DEFAULT 'rule',
    published_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_signals_region_pub ON intel_market_signals(region_id, published_at);

CREATE TABLE IF NOT EXISTS intel_learning_projects (
    project_id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    repo_url TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT '',
    stars INTEGER NOT NULL DEFAULT 0,
    difficulty TEXT NOT NULL DEFAULT 'intermediate',
    est_hours INTEGER NOT NULL DEFAULT 16,
    skill_ids_json TEXT NOT NULL DEFAULT '[]',
    skill_names_json TEXT NOT NULL DEFAULT '[]',
    topics_json TEXT NOT NULL DEFAULT '[]',
    source_name TEXT NOT NULL DEFAULT 'github',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_projects_stars ON intel_learning_projects(stars DESC);

CREATE TABLE IF NOT EXISTS intel_region_role_metrics (
    region_id TEXT NOT NULL,
    region_name TEXT NOT NULL,
    role_family_id TEXT NOT NULL,
    role_family_name TEXT NOT NULL,
    window_days INTEGER NOT NULL,
    snapshot_date TEXT NOT NULL,
    sample_count INTEGER NOT NULL DEFAULT 0,
    salary_sample_count INTEGER NOT NULL DEFAULT 0,
    salary_p25_k REAL,
    salary_p50_k REAL,
    salary_p75_k REAL,
    top_skills_json TEXT NOT NULL DEFAULT '[]',
    sentiment_dist_json TEXT NOT NULL DEFAULT '{}',
    trend_delta REAL NOT NULL DEFAULT 0.0,
    computed_at TEXT NOT NULL,
    PRIMARY KEY (region_id, role_family_id, window_days, snapshot_date)
);

CREATE TABLE IF NOT EXISTS intel_public_graph_edges (
    subgraph TEXT NOT NULL,
    source_label TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    relation TEXT NOT NULL,
    target_label TEXT NOT NULL,
    target_id TEXT NOT NULL,
    target_name TEXT NOT NULL,
    weight REAL NOT NULL DEFAULT 1.0,
    properties_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (subgraph, source_id, relation, target_id)
);

CREATE INDEX IF NOT EXISTS idx_graph_source ON intel_public_graph_edges(source_id, subgraph);
CREATE INDEX IF NOT EXISTS idx_graph_target ON intel_public_graph_edges(target_id, subgraph);

CREATE TABLE IF NOT EXISTS intel_collection_targets (
    target_id TEXT PRIMARY KEY,
    target_type TEXT NOT NULL,
    query_term TEXT NOT NULL,
    region_hint TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT 'data_gap',
    priority INTEGER NOT NULL DEFAULT 1,
    hit_count INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'pending',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_targets_type_status ON intel_collection_targets(target_type, status, priority DESC);
"""


class IntelDatabase:
    """Unified relational store wrapper.

    Uses built-in SQLite out of the box (zero external infra). When `INTEL_DATABASE_URL`
    points to MySQL and `pymysql` is installed, callers can inspect `backend_kind` and
    `mysql_dsn_info()` or switch to MySQL connections via the same table schema.
    """

    def __init__(self, config: IntelConfig) -> None:
        self.config = config
        self.backend_kind = "sqlite"
        self.sqlite_path: Path = config.sqlite_path
        self.mysql_url: str = config.database_url

        if self.mysql_url.startswith("mysql"):
            self.backend_kind = "mysql_configured_sqlite_fallback"
            # Note: local SQLite remains active unless MySQL driver is explicitly wired & reachable.
        self.sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_sqlite_schema()

    def _init_sqlite_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(_SQLITE_DDL)
            job_cols = {r["name"] for r in conn.execute("PRAGMA table_info(intel_job_postings)").fetchall()}
            if "stage_tags_json" not in job_cols:
                conn.execute("ALTER TABLE intel_job_postings ADD COLUMN stage_tags_json TEXT NOT NULL DEFAULT '[]'")
            proj_cols = {r["name"] for r in conn.execute("PRAGMA table_info(intel_learning_projects)").fetchall()}
            if "anti_template_score" not in proj_cols:
                conn.execute("ALTER TABLE intel_learning_projects ADD COLUMN anti_template_score REAL NOT NULL DEFAULT 1.0")
            if "weekend_buildable" not in proj_cols:
                conn.execute("ALTER TABLE intel_learning_projects ADD COLUMN weekend_buildable INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.sqlite_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def mysql_dsn_info(self) -> dict[str, str | int | None] | None:
        if not self.mysql_url.startswith("mysql"):
            return None
        parsed = urlparse(self.mysql_url)
        return {
            "scheme": parsed.scheme,
            "host": parsed.hostname,
            "port": parsed.port or 3306,
            "database": parsed.path.lstrip("/") or None,
        }
