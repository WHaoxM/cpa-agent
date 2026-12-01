# Upstream Provenance & Open-Source Reuse Ledger (`domains/intel-pipeline/`)

Per repository open-source-first policy (`AGENTS.md`), this domain reuses verified open-source protocols, SDKs, public APIs, and sidecar services instead of reinventing scrapers or wire protocols.

| Capability | Upstream Project / Standard | License / Access | Adaptation Boundary in `domains/intel-pipeline/` |
|---|---|---|---|
| **MCP Server & Client** | `modelcontextprotocol/python-sdk` (`mcp.server.fastmcp.FastMCP`, `mcp.client.streamable_http`) | MIT | Used directly in `edge/mcp_server.py` (5 read-only tools) and `collectors/trendradar_collector.py` |
| **HTTP API & Schemas** | `FastAPI` + `Pydantic v2` + `httpx` | MIT / BSD | Used directly for `contracts/`, `collectors/`, and `edge/http_api.py` |
| **Skill & Occupation Ontology** | EU ESCO Official API (`ec.europa.eu/esco/api`) | Open Public API | Consumed read-only via `collectors/esco_collector.py` into `taxonomy_candidates` |
| **Public Job JSON APIs** | Tencent Careers API, Ashby Public Posting API, Greenhouse Job Board API, Remotive API | Public JSON Endpoints (zero-key) | Thin read-only adapters in `collectors/{tencent,ats,remotive}_collector.py` |
| **Hands-on Project Radar** | GitHub Search API (`api.github.com/search/repositories`) | Public REST API | Thin adapter in `collectors/github_projects_collector.py` (optional `GITHUB_TOKEN`) |
| **Domestic Hot-Topic Sidecar** | `sansan0/TrendRadar` (`wantcat/trendradar-mcp`) | MIT | Optional external Docker sidecar in `docker-compose.intel.yml`; consumed via `TRENDRADAR_MCP_URL` |
| **Domestic Community RSS Sidecar** | `DIYgod/RSSHub` (`diygod/rsshub`) | MIT | Optional external Docker sidecar in `docker-compose.intel.yml`; consumed via `RSSHUB_BASE_URL` |
| **Medallion + Time-Decay Analytics** | Bronze → Silver → Gold medallion pattern | Architectural pattern | Thin deterministic Python/SQL implementation (`storage/`, `processors/gold_aggregator.py`) tailored to CPA-Agent's 60d expiry, 30d/90d decay, and Neo4j 3-public-subgraph boundary |
