"""EU ESCO official occupation & skill ontology API collector (zero-key)."""

from __future__ import annotations

from collectors.base import CollectorResult, build_http_client
from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType

_ESCO_SEARCH_API = "https://ec.europa.eu/esco/api/search"


class EscoTaxonomyCollector:
    source_name = "esco_taxonomy"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(
        self,
        *,
        queries: list[str] | None = None,
        limit_per_query: int = 5,
    ) -> CollectorResult:
        result = CollectorResult(source_name=self.source_name)
        target_queries = queries or ["python", "machine learning", "sql"]
        seen_uris: set[str] = set()

        async with build_http_client(self.config) as client:
            for q in target_queries:
                try:
                    resp = await client.get(
                        _ESCO_SEARCH_API,
                        params={"text": q, "type": "skill", "language": "en", "limit": limit_per_query},
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                except Exception as exc:
                    result.errors.append(f"esco q={q}: {exc}")
                    continue

                items = ((payload.get("_embedded") or {}).get("results")) or []
                for item in items:
                    uri = str(item.get("uri") or "")
                    if not uri or uri in seen_uris:
                        continue
                    seen_uris.add(uri)
                    title = str(item.get("title") or "").strip()
                    result.documents.append(
                        RawDocument(
                            source_type=SourceType.ESCO_TAXONOMY,
                            source_name=self.source_name,
                            url=uri,
                            title=title,
                            raw_text=f"ESCO Skill: {title} (query={q})",
                            raw_payload={
                                "uri": uri,
                                "title": title,
                                "class_name": item.get("className") or "Skill",
                                "query": q,
                            },
                        ).ensure_identity()
                    )
        return result
