"""Shared collector base types and HTTP helper."""

from __future__ import annotations

from dataclasses import dataclass, field

import httpx

from contracts.config import IntelConfig
from contracts.source import RawDocument


@dataclass
class CollectorResult:
    source_name: str
    documents: list[RawDocument] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str = ""
    errors: list[str] = field(default_factory=list)


def build_http_client(config: IntelConfig, *, headers: dict[str, str] | None = None) -> httpx.AsyncClient:
    merged_headers = {
        "User-Agent": "cpa-intel-pipeline/0.1 (+https://github.com/WHaoxM/cpa-agent)",
        "Accept": "application/json, application/xml, text/xml, */*",
    }
    if headers:
        merged_headers.update(headers)
    return httpx.AsyncClient(
        timeout=httpx.Timeout(config.http_timeout_seconds),
        headers=merged_headers,
        follow_redirects=True,
    )
