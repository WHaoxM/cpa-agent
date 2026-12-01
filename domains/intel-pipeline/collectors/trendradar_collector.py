"""Placeholder-ready TrendRadar MCP sidecar collector (Zhihu/36Kr/Weibo/Bilibili trends)."""

from __future__ import annotations

from datetime import datetime, timezone

from collectors.base import CollectorResult
from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType


class TrendRadarCollector:
    source_name = "trendradar_sidecar"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(self, *, topics: list[str] | None = None) -> CollectorResult:
        if not self.config.trendradar_mcp_url:
            return CollectorResult(
                source_name=self.source_name,
                skipped=True,
                skip_reason="TRENDRADAR_MCP_URL not configured (optional sidecar placeholder)",
            )

        result = CollectorResult(source_name=self.source_name)
        target_topics = topics or ["AI 大模型 招聘"]
        try:
            from mcp import ClientSession
            from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client
        except Exception as exc:
            result.errors.append(f"mcp client unavailable: {exc}")
            return result

        try:
            http_client = create_mcp_http_client(timeout=self.config.http_timeout_seconds)
            async with streamable_http_client(self.config.trendradar_mcp_url, http_client=http_client) as (
                read_stream,
                write_stream,
                _,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    tools_resp = await session.list_tools()
                    tool_names = [t.name for t in tools_resp.tools]
                    search_tool = next(
                        (n for n in tool_names if "search" in n.lower() or "news" in n.lower()),
                        tool_names[0] if tool_names else None,
                    )
                    if not search_tool:
                        result.errors.append("trendradar MCP exposed no tools")
                        return result

                    for topic in target_topics:
                        call_res = await session.call_tool(search_tool, {"query": topic})
                        text_chunks = [
                            getattr(c, "text", str(c)) for c in (call_res.content or [])
                        ]
                        body = "\n".join(text_chunks).strip()
                        if body:
                            result.documents.append(
                                RawDocument(
                                    source_type=SourceType.TRENDRADAR_MCP,
                                    source_name=self.source_name,
                                    url=f"{self.config.trendradar_mcp_url}#topic={topic}",
                                    title=f"TrendRadar: {topic}",
                                    raw_text=body[:3000],
                                    raw_payload={"topic": topic, "tool": search_tool},
                                    published_at=datetime.now(timezone.utc),
                                ).ensure_identity()
                            )
        except Exception as exc:
            result.errors.append(f"trendradar sidecar error: {exc}")
        return result
