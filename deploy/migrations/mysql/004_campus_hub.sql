-- Authoritative MySQL 8.0 DDL for domains/campus-hub/ (TypeScript)
-- Multi-school tenant registry and student identity bindings (starting with SUSE / 四川轻化工大学 10622).

CREATE TABLE IF NOT EXISTS campus_tenants (
    school_slug VARCHAR(64) PRIMARY KEY,
    school_code VARCHAR(32) NOT NULL UNIQUE,
    school_name VARCHAR(255) NOT NULL,
    protocol VARCHAR(32) NOT NULL,
    sso_base_url VARCHAR(512) NOT NULL DEFAULT '',
    enabled TINYINT(1) NOT NULL DEFAULT 1,
    config_json JSON NOT NULL,
    updated_at VARCHAR(64) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS campus_identity_bindings (
    binding_id VARCHAR(64) PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    school_slug VARCHAR(64) NOT NULL,
    school_code VARCHAR(32) NOT NULL,
    external_uid VARCHAR(128) NOT NULL,
    role VARCHAR(32) NOT NULL DEFAULT 'student',
    college VARCHAR(128) NOT NULL DEFAULT '',
    major VARCHAR(128) NOT NULL DEFAULT '',
    grade_year INT NULL,
    verified_at VARCHAR(64) NOT NULL,
    UNIQUE KEY uk_campus_school_ext (school_slug, external_uid),
    INDEX idx_campus_bind_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT IGNORE INTO campus_tenants (
    school_slug, school_code, school_name, protocol, sso_base_url, enabled, config_json, updated_at
) VALUES (
    'suse',
    '10622',
    '四川轻化工大学',
    'cas',
    '',
    1,
    JSON_OBJECT('campuses', JSON_ARRAY('自贡汇东', '自贡李白河', '宜宾'), 'job_portal', 'https://job.suse.edu.cn/'),
    '2026-12-01T00:00:00Z'
);
