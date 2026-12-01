# Database Migrations (`deploy/migrations/`)

Authoritative schema definitions for stateful infrastructure orchestrated by [`deploy/compose/docker-compose.infra.yml`](../compose/docker-compose.infra.yml).

## Execution Order

### 1. MySQL 8.0 (`localhost:13306`)

```bash
mysql -h 127.0.0.1 -P 13306 -u cpa -p cpa_agent < deploy/migrations/mysql/001_intel_pipeline.sql
mysql -h 127.0.0.1 -P 13306 -u cpa -p cpa_agent < deploy/migrations/mysql/002_cpa_mobile_mcp.sql
mysql -h 127.0.0.1 -P 13306 -u cpa -p cpa_agent < deploy/migrations/mysql/003_account_billing.sql
mysql -h 127.0.0.1 -P 13306 -u cpa -p cpa_agent < deploy/migrations/mysql/004_campus_hub.sql
```

| File | Owning Domain | Scope |
| :--- | :--- | :--- |
| `mysql/001_intel_pipeline.sql` | `domains/intel-pipeline/` | Standard taxonomy, Bronze→Silver→Gold intelligence tables, dynamic data-gap targets |
| `mysql/002_cpa_mobile_mcp.sql` | `domains/cpa-core/` | Owner-bound private workbench profile, personal graph projection, mock/learning logs, application funnel |
| `mysql/003_account_billing.sql` | `domains/account-billing/` | SMS OTP auth, account deletion audit, WeChat Pay V3 / Alipay orders, webhook dedupe, entitlements |
| `mysql/004_campus_hub.sql` | `domains/campus-hub/` | Multi-school tenants (seeded with SUSE 10622) & campus student identity bindings |

### 2. Neo4j 5.x (`bolt://localhost:17687`)

```bash
cypher-shell -a bolt://127.0.0.1:17687 -u neo4j -p "$NEO4J_PASSWORD" -f deploy/migrations/neo4j/001_public_constraints.cypher
```

| File | Owning Domain | Scope |
| :--- | :--- | :--- |
| `neo4j/001_public_constraints.cypher` | `domains/intel-pipeline/` | Public subgraphs ①②③ constraints & unified `(:Skill {skill_id})` anchor index |

## Onboarding Future Domains (Including Multi-Language Domains)

1. Reserve the next sequential number: `mysql/003_<domain>.sql` or `neo4j/002_<domain>.cypher`.
2. Keep table prefixes domain-scoped (`<domain>_*`) and never let `domains/agent-cloud/` directly query business tables.
3. All migrations must be idempotent (`CREATE TABLE IF NOT EXISTS`, `CREATE CONSTRAINT ... IF NOT EXISTS`).
