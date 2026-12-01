# `domains/account-billing` (TypeScript)

Independent identity & billing domain for CPA-Agent monorepo:

- **SMS OTP Auth & Account Deletion**: Built around open-source `better-auth` conventions + `jose` JWT issuance (`packages/contracts/auth_jwt_claims.schema.json`), with rate-limited SMS OTP, cascading account deletion hooks, and audit log.
- **Payment & Entitlements**: Idempotent order state machine (`pending -> paid -> refunded/closed`), webhook replay deduplication, and channel adapters for **Alipay** (official `alipay-sdk`), **WeChat Pay V3** (RSA-SHA256 + AES-256-GCM), and local **Mock** sandbox.
- **Zero Coupling**: Never imports Python domains; downstream `agent-cloud` / `cpa-core` verify signed JWT claims only.

## Commands

```bash
npm install
npm run typecheck
npm test
```
