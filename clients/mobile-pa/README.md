# `clients/mobile-pa` — Mobile Personal Agent Thin Client

> **Boundary**: Zero business logic, zero direct database/LLM/MCP access. Speaks exclusively to `domains/agent-cloud` L4 HTTP/SSE endpoints using wire contracts defined in `packages/contracts/`.

## Core Views

1. **Today（主动简报流）**: Calls `GET /v1/inbox/ranked` (Top-3) and `POST /v1/inbox/{item_id}/feedback` (`useful | too_shallow | dismiss | mute`).
2. **随手扔 / 对话（Stream & Async Clip）**: Streams turns via `POST /v1/threads/{thread_id}/turns/stream` (SSE), renders three-layer evidence cards (`ui_card.schema.json`), and supports one-tap `POST /v1/inbox/clip` background clipping.
3. **我的台账（Living Career Ledger）**: Reads `GET /v1/memory` (`USER.md` / `MEMORY.md`) and `GET /v1/inbox/clips`.

## Local Development

```bash
# 1. Start agent-cloud with the mobile-career-pa profile (from repo root)
./scripts/dev_mobile_pa.sh

# 2. Start mobile-pa thin client
cd clients/mobile-pa
npm install
npm run dev
```

Override API endpoint or actor header via `.env.local`:

```bash
VITE_AGENT_CLOUD_URL=http://127.0.0.1:8000
VITE_ACTOR_USER_ID=demo-student-01
```
