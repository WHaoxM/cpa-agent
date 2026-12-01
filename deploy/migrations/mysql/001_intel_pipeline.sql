-- Authoritative MySQL 8.0 DDL for domains/intel-pipeline/
-- Mirrors storage/database.py (Bronze -> Silver -> Gold + Dynamic Taxonomy + Data-Gap Queue)

CREATE TABLE IF NOT EXISTS std_entities (
    entity_id VARCHAR(128) PRIMARY KEY,
    entity_type VARCHAR(32) NOT NULL,
    canonical_name VARCHAR(255) NOT NULL,
    category VARCHAR(64) NOT NULL DEFAULT '',
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    merged_into_id VARCHAR(128) NULL,
    updated_at VARCHAR(64) NOT NULL,
    INDEX idx_std_entities_type (entity_type, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS std_aliases (
    entity_type VARCHAR(32) NOT NULL,
    alias_lower VARCHAR(191) NOT NULL,
    entity_id VARCHAR(128) NOT NULL,
    source VARCHAR(32) NOT NULL DEFAULT 'seed',
    PRIMARY KEY (entity_type, alias_lower),
    INDEX idx_std_aliases_entity (entity_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS taxonomy_candidates (
    entity_type VARCHAR(32) NOT NULL,
    term_lower VARCHAR(191) NOT NULL,
    display_term VARCHAR(191) NOT NULL,
    hit_count INT NOT NULL DEFAULT 1,
    distinct_sources_json JSON NOT NULL,
    sample_contexts_json JSON NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    target_entity_id VARCHAR(128) NULL,
    updated_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (entity_type, term_lower),
    INDEX idx_candidates_status_hits (status, hit_count DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS taxonomy_meta (
    meta_key VARCHAR(64) PRIMARY KEY,
    version_num INT NOT NULL DEFAULT 1,
    updated_at VARCHAR(64) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intel_raw_documents (
    doc_id VARCHAR(64) PRIMARY KEY,
    source_type VARCHAR(64) NOT NULL,
    source_name VARCHAR(128) NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    title VARCHAR(512) NOT NULL DEFAULT '',
    raw_text MEDIUMTEXT NOT NULL,
    raw_payload_json JSON NOT NULL,
    content_sha256 CHAR(64) NOT NULL UNIQUE,
    published_at VARCHAR(64) NULL,
    fetched_at VARCHAR(64) NOT NULL,
    extract_status VARCHAR(32) NOT NULL DEFAULT 'pending',
    INDEX idx_bronze_source_fetched (source_type, fetched_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intel_job_postings (
    job_id VARCHAR(64) PRIMARY KEY,
    doc_id VARCHAR(64) NOT NULL,
    title VARCHAR(512) NOT NULL,
    company VARCHAR(255) NOT NULL DEFAULT '',
    role_family_id VARCHAR(128) NOT NULL,
    role_family_name VARCHAR(255) NOT NULL,
    region_id VARCHAR(128) NOT NULL,
    region_name VARCHAR(255) NOT NULL,
    salary_min_k DOUBLE NULL,
    salary_max_k DOUBLE NULL,
    salary_currency VARCHAR(16) NOT NULL DEFAULT 'CNY',
    experience_level VARCHAR(64) NOT NULL DEFAULT '',
    stage_tags_json JSON NOT NULL,
    skill_ids_json JSON NOT NULL,
    skill_names_json JSON NOT NULL,
    raw_skills_json JSON NOT NULL,
    summary TEXT NOT NULL,
    source_name VARCHAR(128) NOT NULL DEFAULT '',
    source_url TEXT NOT NULL,
    extractor VARCHAR(32) NOT NULL DEFAULT 'rule',
    published_at VARCHAR(64) NOT NULL,
    last_seen_at VARCHAR(64) NOT NULL,
    expires_at VARCHAR(64) NOT NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    INDEX idx_jobs_region_role (region_id, role_family_id, status),
    INDEX idx_jobs_expires (status, expires_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intel_market_signals (
    signal_id VARCHAR(64) PRIMARY KEY,
    doc_id VARCHAR(64) NOT NULL,
    region_id VARCHAR(128) NOT NULL,
    region_name VARCHAR(255) NOT NULL,
    role_family_id VARCHAR(128) NULL,
    topic VARCHAR(255) NOT NULL,
    sentiment VARCHAR(32) NOT NULL DEFAULT 'neutral',
    summary TEXT NOT NULL,
    skill_ids_json JSON NOT NULL,
    confidence DOUBLE NOT NULL DEFAULT 0.7,
    source_name VARCHAR(128) NOT NULL DEFAULT '',
    source_url TEXT NOT NULL,
    extractor VARCHAR(32) NOT NULL DEFAULT 'rule',
    published_at VARCHAR(64) NOT NULL,
    INDEX idx_signals_region_pub (region_id, published_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intel_learning_projects (
    project_id VARCHAR(64) PRIMARY KEY,
    doc_id VARCHAR(64) NOT NULL,
    repo_url VARCHAR(512) NOT NULL UNIQUE,
    name VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    language VARCHAR(64) NOT NULL DEFAULT '',
    stars INT NOT NULL DEFAULT 0,
    difficulty VARCHAR(32) NOT NULL DEFAULT 'intermediate',
    est_hours INT NOT NULL DEFAULT 16,
    anti_template_score DOUBLE NOT NULL DEFAULT 1.0,
    weekend_buildable TINYINT(1) NOT NULL DEFAULT 0,
    skill_ids_json JSON NOT NULL,
    skill_names_json JSON NOT NULL,
    topics_json JSON NOT NULL,
    source_name VARCHAR(64) NOT NULL DEFAULT 'github',
    updated_at VARCHAR(64) NOT NULL,
    INDEX idx_projects_stars (stars DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intel_region_role_metrics (
    region_id VARCHAR(128) NOT NULL,
    region_name VARCHAR(255) NOT NULL,
    role_family_id VARCHAR(128) NOT NULL,
    role_family_name VARCHAR(255) NOT NULL,
    window_days INT NOT NULL,
    snapshot_date CHAR(10) NOT NULL,
    sample_count INT NOT NULL DEFAULT 0,
    salary_sample_count INT NOT NULL DEFAULT 0,
    salary_p25_k DOUBLE NULL,
    salary_p50_k DOUBLE NULL,
    salary_p75_k DOUBLE NULL,
    top_skills_json JSON NOT NULL,
    sentiment_dist_json JSON NOT NULL,
    trend_delta DOUBLE NOT NULL DEFAULT 0.0,
    computed_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (region_id, role_family_id, window_days, snapshot_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intel_collection_targets (
    target_id VARCHAR(64) PRIMARY KEY,
    target_type VARCHAR(32) NOT NULL,
    query_term VARCHAR(255) NOT NULL,
    region_hint VARCHAR(128) NOT NULL DEFAULT '',
    reason VARCHAR(64) NOT NULL DEFAULT 'data_gap',
    priority INT NOT NULL DEFAULT 1,
    hit_count INT NOT NULL DEFAULT 1,
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    updated_at VARCHAR(64) NOT NULL,
    INDEX idx_targets_type_status (target_type, status, priority DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS intel_platform_documents (
    native_doc_id VARCHAR(64) PRIMARY KEY,
    doc_id VARCHAR(64) NOT NULL,
    platform VARCHAR(64) NOT NULL,
    schema_version VARCHAR(32) NOT NULL,
    url TEXT NOT NULL,
    title VARCHAR(512) NOT NULL DEFAULT '',
    clean_markdown MEDIUMTEXT NOT NULL,
    native_structured_json JSON NOT NULL,
    extracted_by VARCHAR(32) NOT NULL DEFAULT 'deterministic_schema',
    projected_target VARCHAR(64) NULL,
    created_at VARCHAR(64) NOT NULL,
    INDEX idx_native_platform_proj (platform, projected_target)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
