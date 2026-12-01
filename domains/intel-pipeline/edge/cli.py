"""CLI entrypoint (`intel-cli`) for ops, batch runs, taxonomy curation, MCP & HTTP serving."""

from __future__ import annotations

import argparse
import asyncio
import json

import uvicorn

from contracts.config import IntelConfig
from edge.http_api import create_app
from edge.mcp_server import build_mcp_server
from pipelines.job_intel_pipeline import JobIntelPipeline
from pipelines.project_radar_pipeline import ProjectRadarPipeline
from pipelines.runtime import IntelRuntime
from pipelines.sentiment_pipeline import SentimentPipeline
from pipelines.taxonomy_evolution_pipeline import TaxonomyEvolutionPipeline


def _print_json(data: object) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="intel-cli", description="CPA Intel Pipeline CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show storage counts and honest external capability matrix")
    sub.add_parser("seed", help="Bootstrap authoritative YAML seeds into taxonomy store")

    p_jobs = sub.add_parser("run-jobs", help="Run job intelligence pipeline (Tencent/Ashby/Greenhouse/Remotive)")
    p_jobs.add_argument("--sources", nargs="*", help="Subset of sources: tencent ashby greenhouse remotive")

    sub.add_parser("run-sentiment", help="Run sentiment pipeline (public RSS + optional RSSHub/TrendRadar)")
    sub.add_parser("run-projects", help="Run GitHub hands-on project radar pipeline")
    sub.add_parser("sync-esco", help="Sync EU ESCO skill ontology into candidate pool")

    p_brief = sub.add_parser("brief", help="Print Gold market brief for a region and role")
    p_brief.add_argument("--region", default="全国")
    p_brief.add_argument("--role", default="后端开发工程师")
    p_brief.add_argument("--window", type=int, default=30)

    p_mcp = sub.add_parser("serve-mcp", help="Run the 5-tool read-only MCP Server")
    p_mcp.add_argument("--transport", default="stdio", choices=["stdio", "streamable-http"])

    p_api = sub.add_parser("serve-api", help="Run the FastAPI HTTP query & backfill server")
    p_api.add_argument("--host", default="127.0.0.1")
    p_api.add_argument("--port", type=int, default=8090)

    args = parser.parse_args(argv)
    rt = IntelRuntime(IntelConfig.from_env())

    if args.cmd == "status":
        _print_json(rt.status_report())
    elif args.cmd == "seed":
        _print_json(rt.taxonomy.bootstrap_seeds())
    elif args.cmd == "run-jobs":
        res = asyncio.run(JobIntelPipeline(rt).run(sources=args.sources))
        _print_json(res.model_dump(mode="json"))
    elif args.cmd == "run-sentiment":
        res = asyncio.run(SentimentPipeline(rt).run())
        _print_json(res.model_dump(mode="json"))
    elif args.cmd == "run-projects":
        res = asyncio.run(ProjectRadarPipeline(rt).run())
        _print_json(res.model_dump(mode="json"))
    elif args.cmd == "sync-esco":
        res = asyncio.run(TaxonomyEvolutionPipeline(rt).sync_esco())
        _print_json(res.model_dump(mode="json"))
    elif args.cmd == "brief":
        brief = rt.get_market_brief(region=args.region, role=args.role, window_days=args.window)
        _print_json(brief.model_dump(mode="json"))
    elif args.cmd == "serve-mcp":
        server = build_mcp_server(rt)
        server.run(transport=args.transport)
    elif args.cmd == "serve-api":
        uvicorn.run(create_app(rt), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
