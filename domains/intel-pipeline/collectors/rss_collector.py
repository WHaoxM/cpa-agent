"""Native RSS/Atom collector (zero-key) + optional RSSHub sidecar collector."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from typing import Any

from collectors.base import CollectorResult, build_http_client
from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType

_TAG_RE = re.compile(r"<[^>]+>")


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", unescape(_TAG_RE.sub(" ", text or ""))).strip()


def _parse_feed_date(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    val = value.strip()
    try:
        dt = parsedate_to_datetime(val)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.now(timezone.utc)


def _parse_xml_entries(xml_text: str, limit: int) -> list[dict[str, Any]]:
    root = ET.fromstring(xml_text)
    entries: list[dict[str, Any]] = []

    # RSS 2.0 <channel><item>
    for item in root.findall(".//item")[:limit]:
        title = _clean_text(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        desc = _clean_text(item.findtext("description") or "")
        pub = item.findtext("pubDate")
        if title or link:
            entries.append({"title": title, "link": link, "summary": desc, "published": pub})

    if entries:
        return entries

    # Atom <entry>
    ns_strip = lambda tag: tag.split("}", 1)[-1]
    for elem in root.iter():
        if ns_strip(elem.tag) != "entry":
            continue
        title = ""
        link = ""
        summary = ""
        pub = None
        for child in elem:
            cname = ns_strip(child.tag)
            if cname == "title":
                title = _clean_text(child.text or "")
            elif cname == "link":
                href = child.attrib.get("href") or (child.text or "")
                if href and not link:
                    link = href.strip()
            elif cname in ("summary", "content") and not summary:
                summary = _clean_text(child.text or "")
            elif cname in ("published", "updated") and not pub:
                pub = child.text
        if title or link:
            entries.append({"title": title, "link": link, "summary": summary, "published": pub})
        if len(entries) >= limit:
            break
    return entries


class RssCollector:
    source_name = "public_rss"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(
        self,
        *,
        feeds: list[dict[str, Any]],
        limit_per_feed: int = 12,
        source_type: SourceType = SourceType.RSS_FEED,
    ) -> CollectorResult:
        result = CollectorResult(source_name=self.source_name)
        async with build_http_client(self.config) as client:
            for feed in feeds:
                name = str(feed.get("name") or "rss")
                url = str(feed.get("url") or "")
                default_region = str(feed.get("default_region") or "national")
                if not url:
                    continue
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    entries = _parse_xml_entries(resp.text, limit_per_feed)
                except Exception as exc:
                    result.errors.append(f"rss {name}: {exc}")
                    continue

                for entry in entries:
                    entry_url = entry["link"] or url
                    title = entry["title"]
                    summary = entry["summary"][:1000]
                    result.documents.append(
                        RawDocument(
                            source_type=source_type,
                            source_name=name,
                            url=entry_url,
                            title=title,
                            raw_text=f"{title}\n{summary}".strip(),
                            raw_payload={
                                "feed_name": name,
                                "default_region": default_region,
                                "summary": summary,
                            },
                            published_at=_parse_feed_date(entry["published"]),
                        ).ensure_identity()
                    )
        return result


class RssHubCollector:
    """Optional RSSHub sidecar collector. Skips cleanly when RSSHUB_BASE_URL is not configured."""

    source_name = "rsshub_sidecar"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(
        self,
        *,
        routes: list[dict[str, Any]],
        limit_per_feed: int = 10,
    ) -> CollectorResult:
        if not self.config.rsshub_base_url:
            return CollectorResult(
                source_name=self.source_name,
                skipped=True,
                skip_reason="RSSHUB_BASE_URL not configured (optional sidecar placeholder)",
            )
        feeds = [
            {
                "name": f"rsshub:{r.get('name', 'route')}",
                "url": f"{self.config.rsshub_base_url}{r.get('path', '')}",
                "default_region": r.get("default_region", "national"),
            }
            for r in routes
            if r.get("path")
        ]
        rss = RssCollector(self.config)
        res = await rss.collect(feeds=feeds, limit_per_feed=limit_per_feed, source_type=SourceType.RSSHUB_FEED)
        res.source_name = self.source_name
        return res
