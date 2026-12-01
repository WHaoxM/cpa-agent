-- Authoritative MySQL 8.0 DDL for domains/cpa-core/cpa_core/mobile_mcp/
-- Mirrors PrivateWorkbenchStore (owner-bound private career workbench & application funnel).
-- Hard invariant: all queries MUST filter by server-bound owner_key; never trust model-supplied user/student IDs.

CREATE TABLE IF NOT EXISTS cpa_workbench_profiles (
    owner_key VARCHAR(191) PRIMARY KEY,
    profile_version VARCHAR(64) NOT NULL DEFAULT 'v1',
    school_name VARCHAR(255) NOT NULL DEFAULT '',
    degree VARCHAR(64) NOT NULL DEFAULT '',
    major VARCHAR(128) NOT NULL DEFAULT '',
    stage VARCHAR(64) NOT NULL DEFAULT 'unknown',
    target_direction VARCHAR(255) NOT NULL DEFAULT '',
    self_described_tags_json JSON NOT NULL,
    confirmed_skills_json JSON NOT NULL,
    resume_summary TEXT NOT NULL,
    d1_status VARCHAR(32) NOT NULL DEFAULT 'partial',
    updated_at VARCHAR(64) NOT NULL,
    INDEX idx_cpa_profiles_stage (stage, updated_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cpa_personal_graph_entities (
    owner_key VARCHAR(191) NOT NULL,
    entity_id VARCHAR(128) NOT NULL,
    entity_type VARCHAR(64) NOT NULL,
    name VARCHAR(255) NOT NULL,
    aligned_skill_id VARCHAR(128) NOT NULL DEFAULT '',
    evidence_source VARCHAR(64) NOT NULL DEFAULT '',
    PRIMARY KEY (owner_key, entity_id),
    INDEX idx_cpa_pgraph_owner_type (owner_key, entity_type),
    INDEX idx_cpa_pgraph_aligned_skill (owner_key, aligned_skill_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cpa_learning_mock_records (
    record_id VARCHAR(64) PRIMARY KEY,
    owner_key VARCHAR(191) NOT NULL,
    record_type VARCHAR(64) NOT NULL,
    topic VARCHAR(255) NOT NULL,
    summary TEXT NOT NULL,
    weaknesses_json JSON NOT NULL,
    next_actions_json JSON NOT NULL,
    created_at VARCHAR(64) NOT NULL,
    INDEX idx_cpa_learning_owner_created (owner_key, created_at DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS cpa_application_funnel_logs (
    log_id VARCHAR(64) PRIMARY KEY,
    owner_key VARCHAR(191) NOT NULL,
    company VARCHAR(255) NOT NULL DEFAULT '',
    role_family VARCHAR(128) NOT NULL DEFAULT '',
    region VARCHAR(128) NOT NULL DEFAULT '',
    stage_reached VARCHAR(64) NOT NULL DEFAULT 'applied',
    hard_gate_flags_json JSON NOT NULL,
    resume_version_id VARCHAR(64) NOT NULL DEFAULT '',
    created_at VARCHAR(64) NOT NULL,
    INDEX idx_cpa_funnel_owner_created (owner_key, created_at DESC),
    INDEX idx_cpa_funnel_owner_stage (owner_key, stage_reached)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
