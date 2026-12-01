"""FastAPI HTTP facade for Gold queries, taxonomy curation, and sanitized platform backfill."""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

from contracts.config import IntelConfig
from contracts.facts import BackfillPayload
from contracts.taxonomy import EntityType
from pipelines.backfill_pipeline import BackfillPipeline
from pipelines.job_intel_pipeline import JobIntelPipeline
from pipelines.project_radar_pipeline import ProjectRadarPipeline
from pipelines.runtime import IntelRuntime
from pipelines.sentiment_pipeline import SentimentPipeline
from pipelines.taxonomy_evolution_pipeline import TaxonomyEvolutionPipeline


class CandidateDecisionRequest(BaseModel):
    entity_type: EntityType = EntityType.SKILL
    action: Literal["promote", "merge", "reject"]
    canonical_name: str | None = None
    category: str = "discovered"
    target_entity_id: str | None = None


class PipelineRunRequest(BaseModel):
    pipeline: Literal["jobs", "sentiment", "projects", "esco"]


def create_app(runtime: IntelRuntime | None = None) -> FastAPI:
    rt = runtime or IntelRuntime(IntelConfig.from_env())
    app = FastAPI(title="CPA Intel Pipeline API", version="0.1.0")

    @app.get("/health")
    def health() -> dict[str, object]:
        return {"status": "ok", **rt.status_report()}

    @app.get("/v1/brief")
    def get_brief(
        region: str = Query(default="全国"),
        role: str = Query(default="后端开发工程师"),
        window_days: int = Query(default=30, ge=7, le=180),
    ) -> dict[str, object]:
        return rt.get_market_brief(region=region, role=role, window_days=window_days).model_dump(mode="json")

    @app.get("/v1/jobs")
    def search_jobs(
        region: str = Query(default=""),
        role: str = Query(default=""),
        skill: str = Query(default=""),
        keyword: str = Query(default=""),
        limit: int = Query(default=20, ge=1, le=100),
    ) -> dict[str, object]:
        region_id = rt.normalizer.normalize_region(region).entity_id if region.strip() else None
        role_id = rt.normalizer.normalize_role(role).entity_id if role.strip() else None
        skill_node = rt.taxonomy.resolve_alias(EntityType.SKILL, skill) if skill.strip() else None
        jobs = rt.silver.search_jobs(
            region_id=region_id,
            role_family_id=role_id,
            skill_id=skill_node.entity_id if skill_node else None,
            keyword=keyword.strip() or None,
            limit=limit,
        )
        return {"count": len(jobs), "items": [j.model_dump(mode="json") for j in jobs]}

    @app.get("/v1/skill-graph")
    def get_skill_graph(query: str = Query(..., min_length=1)) -> dict[str, object]:
        return rt.query_skill_graph(query=query).model_dump(mode="json")

    @app.get("/v1/projects")
    def search_projects(
        skill: str = Query(default=""),
        difficulty: str = Query(default=""),
        keyword: str = Query(default=""),
        limit: int = Query(default=15, ge=1, le=50),
    ) -> dict[str, object]:
        skill_node = rt.taxonomy.resolve_alias(EntityType.SKILL, skill) if skill.strip() else None
        projects = rt.silver.search_projects(
            skill_id=skill_node.entity_id if skill_node else None,
            difficulty=difficulty.strip() or None,
            keyword=keyword.strip() or None,
            limit=limit,
        )
        return {"count": len(projects), "items": [p.model_dump(mode="json") for p in projects]}

    @app.get("/v1/taxonomy/candidates")
    def list_candidates(
        min_hits: int = Query(default=1, ge=1),
        limit: int = Query(default=50, ge=1, le=200),
    ) -> dict[str, object]:
        items = rt.curator.list_pending(min_hits=min_hits, limit=limit)
        return {
            "taxonomy_version": rt.taxonomy.get_version(),
            "count": len(items),
            "items": [c.model_dump(mode="json") for c in items],
        }

    @app.post("/v1/taxonomy/candidates/{term}/decision")
    def decide_candidate(term: str, req: CandidateDecisionRequest) -> dict[str, object]:
        evo = TaxonomyEvolutionPipeline(rt)
        try:
            return evo.decide_and_backfill(
                entity_type=req.entity_type,
                term=term,
                action=req.action,
                canonical_name=req.canonical_name,
                category=req.category,
                target_entity_id=req.target_entity_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/ingest/backfill")
    def ingest_backfill(payload: BackfillPayload) -> dict[str, object]:
        summary = BackfillPipeline(rt).ingest_feedback(payload)
        return summary.model_dump(mode="json")

    @app.post("/v1/pipelines/run")
    async def run_pipeline(req: PipelineRunRequest) -> dict[str, object]:
        if req.pipeline == "jobs":
            res = await JobIntelPipeline(rt).run()
        elif req.pipeline == "sentiment":
            res = await SentimentPipeline(rt).run()
        elif req.pipeline == "projects":
            res = await ProjectRadarPipeline(rt).run()
        else:
            res = await TaxonomyEvolutionPipeline(rt).sync_esco()
        return res.model_dump(mode="json")

    return app
