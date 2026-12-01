# `domains/campus-hub` (TypeScript)

Multi-university SSO & campus data adapter gateway.

- **One School = One Adapter**: All university-specific auth protocols (Apereo CAS 2.0/3.0, OIDC/OAuth2) and field mappings live under `src/adapters/<school-slug>/`.
- **First Built-in University**: **四川轻化工大学 (`suse`, MOE code `10622`)** + `mock-univ` sandbox.
- **Canonical Output**: Emits normalized `CampusIdentity` (`packages/contracts/campus_identity.schema.json`) with `scoring_effect: "none"` (strictly decoupled from scoring bias).
- **Zero Unauthorized Scraping**: Unconfigured school credentials honestly return `not_configured`.

## Adding University #N

1. Create `src/adapters/<school-slug>/index.ts` implementing `SchoolAdapter` (reusing `src/protocols/cas.ts` or `src/protocols/oidc.ts`).
2. Register the adapter in `src/registry/school-registry.ts`.
3. Add tenant seed metadata to `deploy/migrations/mysql/004_campus_hub.sql`.
