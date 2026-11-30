"""Direct MCP protocol test verifying all 5 read-only career intelligence tools over stdio."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType
from pipelines.job_intel_pipeline import JobIntelPipeline
from pipelines.project_radar_pipeline import ProjectRadarPipeline
from pipelines.runtime import IntelRuntime

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.asyncio
async def test_mcp_server_exposes_five_tools_and_returns_gold_data(tmp_path: Path) -> None:
    data_dir = tmp_path / "mcp_intel_data"
    rt = IntelRuntime(IntelConfig(data_dir=data_dir))
    JobIntelPipeline(rt).process_documents(
        [
            RawDocument(
                source_type=SourceType.TENCENT_CAREERS,
                source_name="tencent_careers",
                url="https://careers.tencent.com/job/mcp-1",
                title="后端开发工程师（Go/Python）",
                raw_text="深圳 25k-45k 要求 Go, Python, Redis, Docker, Kubernetes",
                raw_payload={"company": "腾讯", "location": "深圳"},
            )
        ]
    )
    ProjectRadarPipeline(rt).process_documents(
        [
            RawDocument(
                source_type=SourceType.GITHUB_PROJECT,
                source_name="github_projects",
                url="https://github.com/example/go-k8s-lab",
                title="example/go-k8s-lab",
                raw_text="Hands-on Go and Kubernetes distributed lab",
                raw_payload={
                    "full_name": "example/go-k8s-lab",
                    "description": "Hands-on Go and Kubernetes distributed lab",
                    "language": "Go",
                    "stars": 950,
                    "topics": ["go", "kubernetes"],
                },
            )
        ]
    )

    env = {
        **os.environ,
        "INTEL_DATA_DIR": str(data_dir),
        "BOCHA_API_KEY": "",
        "TAVILY_API_KEY": "",
        "PYTHONPATH": str(ROOT),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "edge.mcp_server", "stdio"],
        cwd=str(ROOT),
        env=env,
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {t.name for t in tools.tools}
            assert names == {
                "intel_market_brief",
                "intel_search_jobs",
                "intel_skill_graph",
                "intel_project_radar",
                "intel_live_search",
            }

            brief_res = await session.call_tool(
                "intel_market_brief", {"region": "深圳", "role": "后端", "window_days": 30}
            )
            brief_data = json.loads(brief_res.content[0].text)
            assert brief_data["region_name"] == "深圳"
            assert brief_data["metrics"]["sample_count"] == 1
            assert brief_data["metrics"]["salary_p50_k"] == 35.0

            jobs_res = await session.call_tool("intel_search_jobs", {"region": "深圳", "skill": "Go"})
            jobs_data = json.loads(jobs_res.content[0].text)
            assert jobs_data["count"] == 1

            graph_res = await session.call_tool("intel_skill_graph", {"query": "后端"})
            graph_data = json.loads(graph_res.content[0].text)
            assert any(e["target_id"] == "skill_go" for e in graph_data["required_skills"])

            proj_res = await session.call_tool("intel_project_radar", {"skill": "Kubernetes"})
            proj_data = json.loads(proj_res.content[0].text)
            assert proj_data["count"] == 1

            live_res = await session.call_tool("intel_live_search", {"query": "深圳后端薪资"})
            live_data = json.loads(live_res.content[0].text)
            assert live_data["status"] == "not_configured"
