"""Placeholder-ready live web search collector (Bocha / Tavily)."""

from __future__ import annotations

from datetime import datetime, timezone

from collectors.base import CollectorResult, build_http_client
from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType


class WebSearchCollector:
    source_name = "live_web_search"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    def active_provider(self) -> str | None:
        if self.config.bocha_api_key:
            return "bocha"
        if self.config.tavily_api_key:
            return "tavily"
        return None

    async def search(self, query: str, *, max_results: int = 5) -> CollectorResult:
        provider = self.active_provider()
        if provider is None:
            return CollectorResult(
                source_name=self.source_name,
                skipped=True,
                skip_reason="BOCHA_API_KEY / TAVILY_API_KEY not configured (placeholder)",
            )
        if provider == "bocha":
            return await self._search_bocha(query, max_results=max_results)
        return await self._search_tavily(query, max_results=max_results)

    async def _search_bocha(self, query: str, *, max_results: int) -> CollectorResult:
        result = CollectorResult(source_name="bocha_search")
        async with build_http_client(
            self.config,
            headers={"Authorization": f"Bearer {self.config.bocha_api_key}"},
        ) as client:
            try:
                resp = await client.post(
                    "https://api.bochaai.com/v1/web-search",
                    json={"query": query, "count": max_results, "freshness": "oneMonth"},
                )
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:
                result.errors.append(f"bocha query={query}: {exc}")
                return result

            pages = (((payload.get("data") or {}).get("webPages") or {}).get("value")) or []
            for item in pages[:max_results]:
                url = str(item.get("url") or "")
                title = str(item.get("name") or "").strip()
                snippet = str(item.get("snippet") or "").strip()
                if not url:
                    continue
                result.documents.append(
                    RawDocument(
                        source_type=SourceType.LIVE_WEB_SEARCH,
                        source_name="bocha_search",
                        url=url,
                        title=title,
                        raw_text=f"{title}\n{snippet}".strip(),
                        raw_payload={"provider": "bocha", "query": query, "snippet": snippet},
                        published_at=datetime.now(timezone.utc),
                    ).ensure_identity()
                )
        return result

    async def _search_tavily(self, query: str, *, max_results: int) -> CollectorResult:
        result = CollectorResult(source_name="tavily_search")
        async with build_http_client(self.config) as client:
            try:
                resp = await client.post(
                    "https://api.tavily.com/search",
                    json={
                        "api_key": self.config.tavily_api_key,
                        "query": query,
                        "max_results": max_results,
                        "search_depth": "basic",
                    },
                )
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:
                result.errors.append(f"tavily query={query}: {exc}")
                return result

            for item in (payload.get("results") or [])[:max_results]:
                url = str(item.get("url") or "")
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("content") or "").strip()
                if not url:
                    continue
                result.documents.append(
                    RawDocument(
                        source_type=SourceType.LIVE_WEB_SEARCH,
                        source_name="tavily_search",
                        url=url,
                        title=title,
                        raw_text=f"{title}\n{snippet}".strip(),
                        raw_payload={"provider": "tavily", "query": query, "snippet": snippet},
                        published_at=datetime.now(timezone.utc),
                    ).ensure_identity()
                )
        return result
