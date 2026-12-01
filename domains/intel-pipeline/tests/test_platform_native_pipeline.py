"""Tests for Platform-Native Silver layer: dirty HTML cleaning, per-platform schemas, Agent schema induction, and late binding."""

from __future__ import annotations

from pathlib import Path

from contracts.config import IntelConfig
from contracts.source import RawDocument, SourceType
from pipelines.native_ingest_pipeline import PlatformNativeIngestPipeline
from processors.platform_cleaner import clean_raw_to_markdown
from storage.database import IntelDatabase
from storage.native_store import PlatformNativeStore


def _make_raw(doc_id: str, source_type: SourceType, source_name: str, title: str, raw_text: str, payload: dict) -> RawDocument:
    return RawDocument(
        doc_id=doc_id,
        source_type=source_type,
        source_name=source_name,
        url=f"https://example.com/{source_name}/{doc_id}",
        title=title,
        raw_text=raw_text,
        raw_payload=payload,
        content_sha256=f"sha_{doc_id}",
    )


def test_clean_raw_to_markdown_strips_dirty_html_and_scripts() -> None:
    dirty = "<div><script>alert(1)</script><h2>岗位职责</h2><p>负责&nbsp;Agent&amp;后端开发</p><style>.a{}</style></div>"
    cleaned = clean_raw_to_markdown(dirty, title="大模型后端")
    assert "alert(1)" not in cleaned
    assert "<div" not in cleaned
    assert "负责 Agent&后端开发" in cleaned
    assert cleaned.startswith("# 大模型后端")


def test_per_platform_native_schemas_and_late_binding_projection(tmp_path: Path) -> None:
    db = IntelDatabase(IntelConfig(data_dir=tmp_path))
    store = PlatformNativeStore(db)
    pipeline = PlatformNativeIngestPipeline(store)

    # 1. Tencent preserves BGName + CategoryName + clean responsibility
    tx_raw = _make_raw(
        "tx1",
        SourceType.TENCENT_CAREERS,
        "tencent",
        "WXG 后端开发",
        "<div>负责微信后台架构<br/>要求熟悉 C++/Go</div>",
        {
            "RecruitPostName": "WXG 后端开发",
            "BGName": "WXG",
            "CategoryName": "技术",
            "LocationName": "深圳",
            "Responsibility": "<p>负责微信后台架构</p>",
            "Requirement": "<p>熟悉 C++/Go</p>",
            "LastUpdateTime": "2026-11-30",
        },
    )
    tx_native = pipeline.ingest_to_native("tencent", [tx_raw])
    assert tx_native[0].native_structured["bg_name"] == "WXG"
    assert "<p>" not in tx_native[0].native_structured["responsibility"]
    assert tx_native[0].projected_target is None

    # 2. GitHub preserves stars + topics + language
    gh_raw = _make_raw(
        "gh1",
        SourceType.GITHUB_PROJECT,
        "github",
        "acme/mini-agent",
        "A clean weekend-buildable agent repo",
        {
            "full_name": "acme/mini-agent",
            "stargazers_count": 1240,
            "forks_count": 95,
            "language": "Python",
            "topics": ["agent", "mcp"],
            "description": "A clean weekend-buildable agent repo",
            "updated_at": "2026-11-30T10:00:00Z",
        },
    )
    gh_native = pipeline.ingest_to_native("github", [gh_raw])
    assert gh_native[0].native_structured["stars"] == 1240
    assert gh_native[0].native_structured["topics"] == ["agent", "mcp"]

    # 3. Brand-new unseen platform (e.g. nowcoder) auto-induces its own schema via PlatformSchemaCompiler
    nc_samples = [
        _make_raw(
            "nc1",
            SourceType.RSS_FEED,
            "nowcoder",
            "字节后端一面面经",
            "<p>手撕 LRU，问了 Redis 持久化</p>",
            {"company": "字节跳动", "interview_round": "一面", "result": "通过"},
        ),
        _make_raw(
            "nc2",
            SourceType.RSS_FEED,
            "nowcoder",
            "美团后端二面面经",
            "<p>手撕限流器，问了 MySQL 索引</p>",
            {"company": "美团", "interview_round": "二面", "result": "通过"},
        ),
    ]
    nc_native = pipeline.ingest_to_native("nowcoder", nc_samples, canonical_target="market_signal")
    assert nc_native[0].schema_version == "v1-induced"
    assert nc_native[0].native_structured["interview_round"] == "一面"
    assert nc_native[0].native_structured["company"] == "字节跳动"

    # 4. Late-Binding projection runs ONLY when requested and marks records projected
    tx_proj = pipeline.project_platform_on_demand("tencent")
    assert len(tx_proj) == 1
    assert tx_proj[0]["canonical_target"] == "job_posting"
    assert tx_proj[0]["company"] == "Tencent"
    assert tx_proj[0]["region_raw"] == "深圳"
    # Second unprojected call returns empty (idempotent)
    assert pipeline.project_platform_on_demand("tencent", unprojected_only=True) == []
