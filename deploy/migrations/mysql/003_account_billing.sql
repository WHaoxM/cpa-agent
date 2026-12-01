-- Authoritative MySQL 8.0 DDL for domains/account-billing/ (TypeScript)
-- Covers SMS OTP auth, account deletion audit, WeChat Pay V3 / Alipay orders, webhook idempotency, and entitlements.

CREATE TABLE IF NOT EXISTS auth_users (
    user_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL DEFAULT 'default',
    phone_e164 VARCHAR(32) NOT NULL UNIQUE,
    display_name VARCHAR(128) NOT NULL DEFAULT '',
    school_code VARCHAR(32) NULL,
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL,
    deleted_at VARCHAR(64) NULL,
    INDEX idx_auth_users_tenant (tenant_id, status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS auth_otp_codes (
    otp_id VARCHAR(64) PRIMARY KEY,
    phone_e164 VARCHAR(32) NOT NULL,
    code_hash CHAR(64) NOT NULL,
    purpose VARCHAR(32) NOT NULL DEFAULT 'login',
    attempts INT NOT NULL DEFAULT 0,
    expires_at VARCHAR(64) NOT NULL,
    consumed_at VARCHAR(64) NULL,
    created_at VARCHAR(64) NOT NULL,
    INDEX idx_auth_otp_phone (phone_e164, created_at DESC)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS auth_deletion_audit (
    audit_id VARCHAR(64) PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    phone_hash CHAR(64) NOT NULL,
    reason VARCHAR(255) NOT NULL DEFAULT '',
    downstream_results_json JSON NOT NULL,
    deleted_at VARCHAR(64) NOT NULL,
    INDEX idx_auth_del_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS billing_orders (
    out_trade_no VARCHAR(64) PRIMARY KEY,
    user_id VARCHAR(64) NOT NULL,
    tenant_id VARCHAR(64) NOT NULL DEFAULT 'default',
    provider VARCHAR(32) NOT NULL,
    sku_code VARCHAR(64) NOT NULL,
    amount_fen INT NOT NULL,
    currency VARCHAR(16) NOT NULL DEFAULT 'CNY',
    status VARCHAR(32) NOT NULL DEFAULT 'pending',
    provider_trade_no VARCHAR(128) NULL,
    idempotency_key VARCHAR(128) NOT NULL UNIQUE,
    paid_at VARCHAR(64) NULL,
    created_at VARCHAR(64) NOT NULL,
    updated_at VARCHAR(64) NOT NULL,
    INDEX idx_billing_orders_user (user_id, created_at DESC),
    INDEX idx_billing_orders_status (status, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS billing_webhook_events (
    provider VARCHAR(32) NOT NULL,
    event_id VARCHAR(128) NOT NULL,
    out_trade_no VARCHAR(64) NOT NULL,
    event_type VARCHAR(64) NOT NULL,
    payload_sha256 CHAR(64) NOT NULL,
    received_at VARCHAR(64) NOT NULL,
    PRIMARY KEY (provider, event_id),
    INDEX idx_billing_wh_trade (out_trade_no)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS billing_entitlements (
    user_id VARCHAR(64) PRIMARY KEY,
    plan VARCHAR(32) NOT NULL DEFAULT 'free',
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    features_json JSON NOT NULL,
    source_order_no VARCHAR(64) NULL,
    expires_at VARCHAR(64) NULL,
    updated_at VARCHAR(64) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
