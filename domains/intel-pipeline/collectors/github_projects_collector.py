"""GitHub Search API collector for hands-on learning projects (zero-key or GITHUB_TOKEN)."""

from __future__ import annotations

from datetime import datetime, timezone

from collectors.base import CollectorResult, build_http_client
from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType

_GITHUB_SEARCH_API = "https://api.github.com/search/repositories"


class GitHubProjectsCollector:
    source_name = "github_projects"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(
        self,
        *,
        queries: list[str] | None = None,
        per_query_limit: int = 8,
    ) -> CollectorResult:
        result = CollectorResult(source_name=self.source_name)
        target_queries = queries or ["langgraph agent tutorial stars:>200"]
        headers = {"Accept": "application/vnd.github+json"}
        if self.config.github_token:
            headers["Authorization"] = f"Bearer {self.config.github_token}"

        seen_urls: set[str] = set()
        async with build_http_client(self.config, headers=headers) as client:
            for query in target_queries:
                try:
                    resp = await client.get(
                        _GITHUB_SEARCH_API,
                        params={
                            "q": query,
                            "sort": "stars",
                            "order": "desc",
                            "per_page": min(per_query_limit, 20),
                        },
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                except Exception as exc:
                    result.errors.append(f"github q={query}: {exc}")
                    continue

                for repo in (payload.get("items") or [])[:per_query_limit]:
                    repo_url = str(repo.get("html_url") or "")
                    if not repo_url or repo_url in seen_urls:
                        continue
                    seen_urls.add(repo_url)
                    full_name = str(repo.get("full_name") or "")
                    desc = str(repo.get("description") or "").strip()
                    language = str(repo.get("language") or "").strip()
                    stars = int(repo.get("stargazers_count") or 0)
                    topics = [str(t) for t in (repo.get("topics") or [])]
                    updated_raw = str(repo.get("pushed_at") or repo.get("updated_at") or "")
                    try:
                        updated_at = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
                    except ValueError:
                        updated_at = datetime.now(timezone.utc)

                    result.documents.append(
                        RawDocument(
                            source_type=SourceType.GITHUB_PROJECT,
                            source_name=self.source_name,
                            url=repo_url,
                            title=full_name,
                            raw_text=f"{full_name}\nLanguage: {language}\nTopics: {', '.join(topics)}\n{desc}",
                            raw_payload={
                                "full_name": full_name,
                                "description": desc,
                                "language": language,
                                "stars": stars,
                                "topics": topics,
                                "query": query,
                            },
                            published_at=updated_at,
                        ).ensure_identity()
                    )
        return result
