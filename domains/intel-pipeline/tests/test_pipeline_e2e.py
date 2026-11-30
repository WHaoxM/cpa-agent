"""End-to-end deterministic offline tests for Bronze -> Silver -> Gold, taxonomy evolution, graph & HTTP API."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from contracts.config import IntelConfig
from contracts.facts import BackfillPayload
from contracts.metrics import GraphEdge
from contracts.source import RawDocument, SourceType
from contracts.taxonomy import EntityType
from edge.http_api import create_app
from pipelines.backfill_pipeline import BackfillPipeline
from pipelines.job_intel_pipeline import JobIntelPipeline
from pipelines.project_radar_pipeline import ProjectRadarPipeline
from pipelines.runtime import IntelRuntime
from pipelines.sentiment_pipeline import SentimentPipeline
from pipelines.taxonomy_evolution_pipeline import TaxonomyEvolutionPipeline


@pytest.fixture()
def runtime(tmp_path: Path) -> IntelRuntime:
    cfg = IntelConfig(data_dir=tmp_path / "intel_data")
    return IntelRuntime(cfg)


def test_bronze_idempotency_silver_expiry_and_time_decay_gold(runtime: IntelRuntime) -> None:
    now = datetime.now(timezone.utc)
    docs = [
        RawDocument(
            source_type=SourceType.TENCENT_CAREERS,
            source_name="tencent_careers",
            url="https://careers.tencent.com/job/1",
            title="AI Agent 大模型应用工程师",
            raw_text="北京 30k-50k 熟练掌握 Python, FastAPI, LLM, RAG, AI Agent, vLLM 推理优化",
            raw_payload={"company": "腾讯", "location": "北京"},
            published_at=now - timedelta(days=2),
        ),
        RawDocument(
            source_type=SourceType.TENCENT_CAREERS,
            source_name="tencent_careers",
            url="https://careers.tencent.com/job/2",
            title="大模型后端开发工程师",
            raw_text="北京 20k-30k 要求 Python, Redis, Docker, LLM, vLLM",
            raw_payload={"company": "腾讯", "location": "北京"},
            published_at=now - timedelta(days=18),
        ),
        RawDocument(
            source_type=SourceType.TENCENT_CAREERS,
            source_name="tencent_careers",
            url="https://careers.tencent.com/job/old_expired",
            title="过期的大模型工程师",
            raw_text="北京 15k-20k Python",
            raw_payload={"company": "OldCorp", "location": "北京"},
            published_at=now - timedelta(days=75),  # > 60d expiry
        ),
    ]

    pipeline = JobIntelPipeline(runtime)
    s1 = pipeline.process_documents(docs)
    assert s1.new_bronze_docs == 3
    assert s1.silver_records == 3
    assert s1.gold_snapshots >= 2
    assert s1.graph_edges_written > 0

    # Re-ingesting identical docs is idempotent in Bronze
    s2 = pipeline.process_documents(docs)
    assert s2.new_bronze_docs == 0

    # Active jobs exclude the 75-day-old expired posting
    active_jobs = runtime.silver.search_jobs(region_id="reg_beijing", only_active=True)
    assert len(active_jobs) == 2
    assert all(j.title != "过期的大模型工程师" for j in active_jobs)

    # Gold metrics reflect salary percentiles & top skills
    brief = runtime.get_market_brief(region="北京", role="大模型", window_days=30)
    assert brief.metrics is not None
    assert brief.metrics.sample_count == 2
    assert brief.metrics.salary_p50_k == 32.5  # mids: 40k and 25k
    top_names = [s.canonical_name for s in brief.metrics.top_skills]
    assert "Python" in top_names
    assert "LLM" in top_names


def test_new_term_candidate_discovery_promotion_and_30d_backfill(runtime: IntelRuntime) -> None:
    now = datetime.now(timezone.utc)
    docs = [
        RawDocument(
            source_type=SourceType.TENCENT_CAREERS,
            source_name="tencent_careers",
            url="https://example.com/j1",
            title="AI Engineer",
            raw_text="上海 35k-50k 需要 Python, FastMCP, SGLang 高性能推理",
            raw_payload={"company": "AIStudio", "location": "上海"},
            published_at=now - timedelta(days=1),
        ),
        RawDocument(
            source_type=SourceType.ASHBY_ATS,
            source_name="ashby:openai",
            url="https://example.com/j2",
            title="Applied AI Engineer",
            raw_text="上海 40k-60k Build services with Python and SGLang",
            raw_payload={"company": "OpenAI", "location": "上海"},
            published_at=now - timedelta(days=3),
        ),
    ]
    JobIntelPipeline(runtime).process_documents(docs)

    pending = runtime.curator.list_pending(min_hits=2)
    terms = {c.term_lower: c for c in pending}
    assert "sglang" in terms
    assert terms["sglang"].hit_count >= 2
    assert len(terms["sglang"].distinct_sources) == 2

    # Promote SGLang -> bumps taxonomy version + backfills recent 30d jobs & Gold
    old_ver = runtime.taxonomy.get_version()
    evo = TaxonomyEvolutionPipeline(runtime)
    result = evo.decide_and_backfill(
        entity_type=EntityType.SKILL,
        term="sglang",
        action="promote",
        canonical_name="SGLang",
        category="ai_ml",
    )
    assert result["taxonomy_version"] == old_ver + 1
    assert result["renormalized_jobs"] == 2

    jobs = runtime.silver.search_jobs(skill_id="skill_sglang")
    assert len(jobs) == 2


def test_public_graph_boundary_and_project_radar(runtime: IntelRuntime) -> None:
    # Private graph nodes must be strictly rejected
    with pytest.raises(PermissionError):
        runtime.graph.upsert_edges(
            [
                GraphEdge(
                    subgraph="job_skill",
                    source_label="PersonalGraphSnapshot",
                    source_id="u_1",
                    source_name="User 1",
                    relation="HAS_ENTITY",
                    target_label="Skill",
                    target_id="skill_python",
                    target_name="Python",
                )
            ]
        )

    # Project radar projects into subgraph 3 (skill_learning)
    proj_doc = RawDocument(
        source_type=SourceType.GITHUB_PROJECT,
        source_name="github_projects",
        url="https://github.com/example/langgraph-agent-starter",
        title="example/langgraph-agent-starter",
        raw_text="Beginner tutorial for Python AI Agent with LangGraph and FastAPI",
        raw_payload={
            "full_name": "example/langgraph-agent-starter",
            "description": "Beginner tutorial for Python AI Agent with LangGraph and FastAPI",
            "language": "Python",
            "stars": 1800,
            "topics": ["agent", "langgraph", "fastapi"],
        },
    )
    ProjectRadarPipeline(runtime).process_documents([proj_doc])

    view = runtime.query_skill_graph(query="AI Agent")
    assert view.anchor_id == "skill_agent"
    assert any(e.target_name == "example/langgraph-agent-starter" for e in view.practice_projects)
    assert any(e.target_id == "skill_llm" for e in view.prerequisites)


def test_backfill_closes_loop_into_gold_and_http_api(runtime: IntelRuntime) -> None:
    # Sentiment + platform feedback backfill
    SentimentPipeline(runtime).process_documents(
        [
            RawDocument(
                source_type=SourceType.RSS_FEED,
                source_name="v2ex_jobs",
                url="https://v2ex.com/t/1",
                title="杭州 AI 大模型方向今年扩招，机会多",
                raw_text="杭州很多团队在急招大模型应用工程师，要求 Python 和 Agent 经验",
                raw_payload={"default_region": "hangzhou"},
            )
        ]
    )

    BackfillPipeline(runtime).ingest_feedback(
        BackfillPayload(
            kind="job_posting",
            title="大模型应用开发",
            content="杭州 28k-42k 需要 Python, FastAPI, RAG",
            source_url="https://cpa-core.internal/feedback/1",
            region_hint="杭州",
            role_hint="AI工程师",
            company="杭州某科技公司",
        )
    )

    client = TestClient(create_app(runtime))
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["bronze_documents"] == 2
    assert any(c["name"] == "live_web_search" and c["status"] == "not_configured" for c in body["capabilities"])

    brief_resp = client.get("/v1/brief", params={"region": "杭州", "role": "大模型"})
    assert brief_resp.status_code == 200
    brief = brief_resp.json()
    assert brief["metrics"]["sample_count"] == 1
    assert brief["metrics"]["sentiment_dist"]["positive"] >= 1


@pytest.mark.asyncio
async def test_live_search_honestly_reports_not_configured_without_key(runtime: IntelRuntime) -> None:
    res = await runtime.live_search_and_backfill(query="北京 AI 工程师薪资")
    assert res.status == "not_configured"
    assert "BOCHA_API_KEY" in res.required_env
    assert res.backfilled_docs == 0


def test_dynamic_query_planner_and_data_gap_feedback_loop(runtime: IntelRuntime) -> None:
    # 1. Querying a sparse/missing region+role automatically records data-gap targets
    brief = runtime.get_market_brief(region="成都", role="算法工程师", window_days=30)
    assert brief.metrics is None
    assert runtime.targets.pending_count() >= 2

    # 2. QueryPlanner prioritizes those exact gaps for jobs & sentiment without hardcoded YAML keywords
    job_plan = runtime.planner.plan_job_gap_keywords(limit=3)
    assert "算法工程师" in job_plan.queries
    assert len(job_plan.consumed_target_ids) == 1

    sent_plan = runtime.planner.plan_sentiment_topics(max_topics=3)
    assert any("成都" in t and "算法工程师" in t for t in sent_plan.queries)

    # 3. GitHub project planner dynamically derives queries from authoritative taxonomy
    gh_plan = runtime.planner.plan_github_project_queries(max_queries=4)
    assert len(gh_plan.queries) == 4

    # 4. Fulfilling consumed targets clears them from pending queue
    runtime.targets.mark_fulfilled(job_plan.consumed_target_ids)
    assert not any(t.target_type == "job" for t in runtime.targets.list_pending())


def test_stage_tags_and_anti_template_project_ranker(runtime: IntelRuntime) -> None:
    JobIntelPipeline(runtime).process_documents(
        [
            RawDocument(
                source_type=SourceType.TENCENT_CAREERS,
                source_name="tencent_careers",
                url="https://careers.tencent.com/intern/1",
                title="2027届暑期实习生-AI大模型后端",
                raw_text="深圳 暑期实习 Python FastAPI LLM",
                raw_payload={"company": "腾讯", "location": "深圳"},
            ),
            RawDocument(
                source_type=SourceType.TENCENT_CAREERS,
                source_name="tencent_careers",
                url="https://careers.tencent.com/senior/1",
                title="资深后端架构师（5年以上）",
                raw_text="深圳 社招 5年以上 Go Kubernetes",
                raw_payload={"company": "腾讯", "location": "深圳"},
            ),
        ]
    )
    intern_jobs = runtime.silver.search_jobs(stage="intern")
    assert len(intern_jobs) == 1
    assert "intern" in intern_jobs[0].stage_tags

    ProjectRadarPipeline(runtime).process_documents(
        [
            RawDocument(
                source_type=SourceType.GITHUB_PROJECT,
                source_name="github_projects",
                url="https://github.com/example/ruoyi-mall-admin-template",
                title="example/ruoyi-mall-admin-template",
                raw_text="Generic ruoyi mall-admin CRUD template with Python",
                raw_payload={
                    "full_name": "example/ruoyi-mall-admin-template",
                    "description": "Generic ruoyi mall-admin CRUD template with Python",
                    "language": "Python",
                    "stars": 9000,
                    "topics": ["python", "admin-template"],
                },
            ),
            RawDocument(
                source_type=SourceType.GITHUB_PROJECT,
                source_name="github_projects",
                url="https://github.com/example/agent-eval-starter",
                title="example/agent-eval-starter",
                raw_text="Beginner starter for Python FastAPI LLM AI Agent",
                raw_payload={
                    "full_name": "example/agent-eval-starter",
                    "description": "Beginner starter for Python FastAPI LLM AI Agent",
                    "language": "Python",
                    "stars": 1200,
                    "topics": ["python", "fastapi", "llm", "agent"],
                },
            ),
        ]
    )
    ranked = runtime.rank_projects(missing_skills=["Python", "FastAPI", "LLM"], max_hours=20, limit=5)
    assert len(ranked) == 1
    assert ranked[0]["name"] == "example/agent-eval-starter"
    assert ranked[0]["weekend_buildable"] is True
    assert ranked[0]["anti_template_score"] == 1.0


