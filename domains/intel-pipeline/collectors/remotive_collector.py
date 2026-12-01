"""Remotive public remote jobs API collector (zero-key)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from html import unescape

from collectors.base import CollectorResult, build_http_client
from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType

_REMOTIVE_API = "https://remotive.com/api/remote-jobs"
_TAG_RE = re.compile(r"<[^>]+>")


class RemotiveCollector:
    source_name = "remotive_jobs"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(
        self,
        *,
        categories: list[str] | None = None,
        limit: int = 20,
    ) -> CollectorResult:
        result = CollectorResult(source_name=self.source_name)
        cats = categories or ["software-dev"]
        seen_urls: set[str] = set()

        async with build_http_client(self.config) as client:
            for category in cats:
                try:
                    resp = await client.get(_REMOTIVE_API, params={"category": category, "limit": limit})
                    resp.raise_for_status()
                    payload = resp.json()
                except Exception as exc:
                    result.errors.append(f"remotive category={category}: {exc}")
                    continue

                for job in (payload.get("jobs") or [])[:limit]:
                    url = str(job.get("url") or "")
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    title = str(job.get("title") or "").strip()
                    company = str(job.get("company_name") or "").strip()
                    location = str(job.get("candidate_required_location") or "Remote").strip()
                    tags = [str(t) for t in (job.get("tags") or [])]
                    desc = re.sub(r"\s+", " ", unescape(_TAG_RE.sub(" ", str(job.get("description") or ""))))[:1200]
                    pub_raw = str(job.get("publication_date") or "")
                    try:
                        pub_at = datetime.fromisoformat(pub_raw.replace("Z", "+00:00"))
                        if pub_at.tzinfo is None:
                            pub_at = pub_at.replace(tzinfo=timezone.utc)
                    except ValueError:
                        pub_at = datetime.now(timezone.utc)

                    result.documents.append(
                        RawDocument(
                            source_type=SourceType.REMOTIVE_JOBS,
                            source_name=self.source_name,
                            url=url,
                            title=title,
                            raw_text=f"{title}\nCompany: {company}\nLocation: {location}\nTags: {', '.join(tags)}\n{desc}",
                            raw_payload={
                                "company": company,
                                "location": location,
                                "tags": tags,
                                "salary": job.get("salary") or "",
                                "category": category,
                            },
                            published_at=pub_at,
                        ).ensure_identity()
                    )
        return result
