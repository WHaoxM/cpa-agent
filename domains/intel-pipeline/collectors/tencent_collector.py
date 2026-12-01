"""Tencent Careers official public JSON API collector (zero-key)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from collectors.base import CollectorResult, build_http_client
from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType

_TENCENT_API = "https://careers.tencent.com/tencentcareer/api/post/Query"


class TencentCareersCollector:
    source_name = "tencent_careers"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(
        self,
        *,
        keywords: list[str] | None = None,
        page_size: int = 20,
        full_sweep_pages: int = 2,
        max_pages: int = 1,
    ) -> CollectorResult:
        result = CollectorResult(source_name=self.source_name)
        seen_ids: set[str] = set()

        # Build query plan: broad full-sweep (empty keyword) + optional dynamic gap keywords
        plan: list[tuple[str, int]] = []
        if full_sweep_pages > 0:
            plan.append(("", full_sweep_pages))
        for kw in keywords or []:
            clean_kw = kw.strip()
            if clean_kw:
                plan.append((clean_kw, max_pages))

        async with build_http_client(self.config) as client:
            for kw, pages in plan:
                for page in range(1, pages + 1):
                    params: dict[str, Any] = {
                        "pageIndex": page,
                        "pageSize": page_size,
                        "language": "zh-cn",
                        "area": "cn",
                    }
                    if kw:
                        params["keyword"] = kw
                    try:
                        resp = await client.get(_TENCENT_API, params=params)
                        resp.raise_for_status()
                        payload = resp.json()
                    except Exception as exc:
                        result.errors.append(f"tencent kw={kw or 'ALL'} page={page}: {exc}")
                        continue

                    posts = ((payload.get("Data") or {}).get("Posts")) or []
                    for post in posts:
                        post_id = str(post.get("PostId") or post.get("RecruitPostId") or "")
                        if not post_id or post_id in seen_ids:
                            continue
                        seen_ids.add(post_id)
                        doc = self._to_document(post, kw)
                        result.documents.append(doc)
        return result

    def _to_document(self, post: dict[str, Any], keyword: str) -> RawDocument:
        title = str(post.get("RecruitPostName") or "").strip()
        location = str(post.get("LocationName") or "").strip()
        category = str(post.get("CategoryName") or "").strip()
        responsibility = str(post.get("Responsibility") or "").strip()
        post_url = str(post.get("PostURL") or f"https://careers.tencent.com/jobdesc.html?postId={post.get('PostId', '')}")
        last_update = str(post.get("LastUpdateTime") or "").strip()
        published_at = _parse_tencent_date(last_update)

        raw_text = "\n".join(
            part
            for part in (
                f"职位: {title}",
                "公司: 腾讯",
                f"城市: {location}" if location else "",
                f"类别: {category}" if category else "",
                f"关键词: {keyword}",
                f"职责: {responsibility}" if responsibility else "",
            )
            if part
        )
        return RawDocument(
            source_type=SourceType.TENCENT_CAREERS,
            source_name=self.source_name,
            url=post_url,
            title=title,
            raw_text=raw_text,
            raw_payload={
                "company": "腾讯",
                "location": location,
                "category": category,
                "keyword": keyword,
                "post_id": post.get("PostId"),
                "responsibility": responsibility,
            },
            published_at=published_at,
        ).ensure_identity()


def _parse_tencent_date(value: str) -> datetime:
    for fmt in ("%Y年%m月%d日", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return datetime.now(timezone.utc)
