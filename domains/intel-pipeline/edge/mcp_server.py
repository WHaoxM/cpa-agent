"""Read-only 5-tool MCP Server for domains/agent-cloud/ and external MCP clients.

Tools exposed:
  1. intel_market_brief   — Gold 30d/90d region+role brief (salary, top skills, trend, sentiment)
  2. intel_search_jobs    — Active Silver job postings filtered by region/role/skill/keyword
  3. intel_skill_graph    — Unified public graph view (required skills, prerequisites, transitions, projects)
  4. intel_project_radar  — Hands-on GitHub learning projects matched by skill & difficulty
  5. intel_live_search    — Live web search with automatic Bronze->Silver->Gold backfill (honest not_configured when key missing)
"""

from __future__ import annotations

import json
import sys
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

from contracts.config import IntelConfig
from contracts.taxonomy import EntityType
from pipelines.runtime import IntelRuntime


def build_mcp_server(runtime: IntelRuntime | None = None) -> _MCPServer:
    rt = runtime or IntelRuntime(IntelConfig.from_env())
    mcp = _MCPServer("cpa-intel-pipeline")

    @mcp.tool()
    def intel_market_brief(
        region: str = "全国",
        role: str = "后端开发工程师",
        window_days: int = 30,
    ) -> str:
        """Query Gold-layer career market brief for a region and role family (30d or 90d time-decayed metrics)."""
        brief = rt.get_market_brief(region=region, role=role, window_days=window_days)
        return json.dumps(brief.model_dump(mode="json"), ensure_ascii=False, indent=2)

    @mcp.tool()
    def intel_search_jobs(
        region: str = "",
        role: str = "",
        skill: str = "",
        keyword: str = "",
        limit: int = 10,
    ) -> str:
        """Search active (non-expired) job postings in Silver store by region, role family, skill, or keyword."""
        region_id = rt.normalizer.normalize_region(region).entity_id if region.strip() else None
        role_id = rt.normalizer.normalize_role(role).entity_id if role.strip() else None
        skill_node = rt.taxonomy.resolve_alias(EntityType.SKILL, skill) if skill.strip() else None
        skill_id = skill_node.entity_id if skill_node else None

        jobs = rt.silver.search_jobs(
            region_id=region_id,
            role_family_id=role_id,
            skill_id=skill_id,
            keyword=keyword.strip() or None,
            only_active=True,
            limit=max(1, min(limit, 30)),
        )
        payload: dict[str, Any] = {
            "count": len(jobs),
            "filters": {
                "region_id": region_id,
                "role_family_id": role_id,
                "skill_id": skill_id,
                "keyword": keyword.strip() or None,
            },
            "jobs": [
                {
                    "job_id": j.job_id,
                    "title": j.title,
                    "company": j.company,
                    "region": j.region_name,
                    "role": j.role_family_name,
                    "salary_k": [j.salary_min_k, j.salary_max_k] if j.salary_min_k is not None else None,
                    "skills": j.skill_names,
                    "source_name": j.source_name,
                    "source_url": j.source_url,
                    "published_at": j.published_at.date().isoformat(),
                }
                for j in jobs
            ],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @mcp.tool()
    def intel_skill_graph(query: str) -> str:
        """Query the public career knowledge graph (subgraphs 1/2/3) for a role or skill."""
        view = rt.query_skill_graph(query=query)
        return json.dumps(view.model_dump(mode="json"), ensure_ascii=False, indent=2)

    @mcp.tool()
    def intel_project_radar(
        skill: str = "",
        difficulty: str = "",
        keyword: str = "",
        limit: int = 8,
    ) -> str:
        """Find hands-on GitHub practice projects filtered by normalized skill, difficulty, or keyword."""
        skill_node = rt.taxonomy.resolve_alias(EntityType.SKILL, skill) if skill.strip() else None
        skill_id = skill_node.entity_id if skill_node else None
        diff = difficulty.strip().lower() or None
        if diff not in (None, "beginner", "intermediate", "advanced"):
            diff = None

        projects = rt.silver.search_projects(
            skill_id=skill_id,
            difficulty=diff,
            keyword=keyword.strip() or None,
            limit=max(1, min(limit, 25)),
        )
        payload = {
            "count": len(projects),
            "projects": [
                {
                    "name": p.name,
                    "repo_url": p.repo_url,
                    "stars": p.stars,
                    "language": p.language,
                    "difficulty": p.difficulty,
                    "est_hours": p.est_hours,
                    "skills": p.skill_names,
                    "description": p.description,
                }
                for p in projects
            ],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def intel_live_search(query: str, max_results: int = 5) -> str:
        """Run a live web search (Bocha/Tavily) and backfill findings into Bronze->Silver->Gold.

        Returns status='not_configured' honestly when no search API key is set.
        """
        res = await rt.live_search_and_backfill(
            query=query,
            max_results=max(1, min(max_results, 10)),
        )
        return json.dumps(res.model_dump(mode="json"), ensure_ascii=False, indent=2)

    return mcp


def main() -> None:
    transport = "stdio"
    if len(sys.argv) > 1 and sys.argv[1] in ("stdio", "streamable-http", "sse"):
        transport = sys.argv[1]
    server = build_mcp_server()
    server.run(transport=transport)  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
