"""Public ATS job board collectors: Ashby & Greenhouse (zero-key JSON APIs)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from html import unescape

from collectors.base import CollectorResult, build_http_client
from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType

_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", unescape(_TAG_RE.sub(" ", text or ""))).strip()


def _parse_iso(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)


class AshbyCollector:
    source_name = "ashby_ats"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(
        self,
        *,
        boards: list[str] | None = None,
        limit_per_board: int = 15,
    ) -> CollectorResult:
        result = CollectorResult(source_name=self.source_name)
        target_boards = boards or ["openai", "cursor"]

        async with build_http_client(self.config) as client:
            for board in target_boards:
                url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    payload = resp.json()
                except Exception as exc:
                    result.errors.append(f"ashby board={board}: {exc}")
                    continue

                jobs = (payload.get("jobs") or [])[:limit_per_board]
                for job in jobs:
                    title = str(job.get("title") or "").strip()
                    location = str(job.get("location") or "Remote").strip()
                    department = str(job.get("department") or "").strip()
                    job_url = str(job.get("jobUrl") or job.get("applyUrl") or url)
                    desc = _strip_html(str(job.get("descriptionPlain") or job.get("descriptionHtml") or ""))[:1500]
                    raw_text = f"{title}\nCompany: {board}\nLocation: {location}\nDepartment: {department}\n{desc}"
                    result.documents.append(
                        RawDocument(
                            source_type=SourceType.ASHBY_ATS,
                            source_name=f"ashby:{board}",
                            url=job_url,
                            title=title,
                            raw_text=raw_text,
                            raw_payload={
                                "company": board.capitalize(),
                                "location": location,
                                "department": department,
                                "is_remote": bool(job.get("isRemote")),
                            },
                            published_at=_parse_iso(job.get("publishedAt")),
                        ).ensure_identity()
                    )
        return result


class GreenhouseCollector:
    source_name = "greenhouse_ats"

    def __init__(self, config: IntelConfig) -> None:
        self.config = config

    async def collect(
        self,
        *,
        boards: list[str] | None = None,
        limit_per_board: int = 15,
    ) -> CollectorResult:
        result = CollectorResult(source_name=self.source_name)
        target_boards = boards or ["anthropic", "stripe"]

        async with build_http_client(self.config) as client:
            for board in target_boards:
                url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs"
                try:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    payload = resp.json()
                except Exception as exc:
                    result.errors.append(f"greenhouse board={board}: {exc}")
                    continue

                jobs = (payload.get("jobs") or [])[:limit_per_board]
                for job in jobs:
                    title = str(job.get("title") or "").strip()
                    loc_obj = job.get("location") or {}
                    location = str(loc_obj.get("name") or "Remote").strip()
                    job_url = str(job.get("absolute_url") or url)
                    raw_text = f"{title}\nCompany: {board}\nLocation: {location}"
                    result.documents.append(
                        RawDocument(
                            source_type=SourceType.GREENHOUSE_ATS,
                            source_name=f"greenhouse:{board}",
                            url=job_url,
                            title=title,
                            raw_text=raw_text,
                            raw_payload={
                                "company": board.capitalize(),
                                "location": location,
                                "job_id": job.get("id"),
                            },
                            published_at=_parse_iso(job.get("updated_at")),
                        ).ensure_identity()
                    )
        return result
