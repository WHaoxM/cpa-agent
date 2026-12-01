# `domains/intel-pipeline/` — Career Intelligence Data & MCP Domain

Independent, 5-layer data collection, normalization, Bronze→Silver→Gold time-decay analytics, public knowledge graph projection (subgraphs ①②③ only), and 5-tool read-only MCP Server domain for CPA-Agent.

## Architecture (Strict 5-Layer Linear DAG)

```text
contracts (L0) -> storage & collectors (L1) -> processors (L2) -> pipelines (L3) -> edge (L4)
```

Enforced by [`tests/test_architecture_boundaries.py`](tests/test_architecture_boundaries.py) (zero imports of `backend`, `cpa_core`, or `agent_cloud`).

## Quickstart (Zero-Key, Local SQLite)

```bash
cd domains/intel-pipeline
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# 1. Inspect honest capability matrix (live zero-key sources vs placeholder keys)
.venv/bin/intel-cli status

# 2. Run live zero-key collectors -> Bronze -> Silver -> Gold -> Public Graph
.venv/bin/intel-cli run-jobs --sources tencent ashby
.venv/bin/intel-cli run-projects
.venv/bin/intel-cli run-sentiment

# 3. Query Gold market brief
.venv/bin/intel-cli brief --region 北京 --role 大模型

# 4. Serve 5-tool read-only MCP Server (stdio or streamable-http)
.venv/bin/intel-cli serve-mcp --transport stdio

# 5. Serve FastAPI HTTP query & backfill facade
.venv/bin/intel-cli serve-api --port 8090
```

## Optional External Keys & Sidecars

Copy [`.env.example`](.env.example) to `.env`. Unconfigured keys/URLs stay in clean placeholder state (batch collectors skip gracefully; `intel_live_search` honestly returns `status: "not_configured"`).

To enable domestic community RSS (`RSSHub`) and hot-topic sentiment (`TrendRadar`), start the optional sidecars:

```bash
docker compose -f docker-compose.intel.yml up -d
```

## 5 Read-Only MCP Tools (for `domains/agent-cloud/`)

1. `intel_market_brief(region, role, window_days=30)` — Gold 30d/90d salary, top skills, trend & sentiment
2. `intel_search_jobs(region, role, skill, keyword, limit=10)` — Active (non-expired) Silver jobs
3. `intel_skill_graph(query)` — Public graph subgraphs ①②③ anchored on `(:Skill {skill_id})`
4. `intel_project_radar(skill, difficulty, keyword, limit=8)` — Hands-on GitHub practice projects
5. `intel_live_search(query, max_results=5)` — Live web search with Bronze→Silver→Gold backfill
