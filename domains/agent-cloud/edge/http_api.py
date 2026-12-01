"""FastAPI HTTP + true incremental SSE delivery edge for agent-cloud."""

from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from contracts import (
    ActorScope,
    ApprovalResolution,
    ExplicitContext,
    ImplicitContextRef,
    ItemEvent,
    PermissionMode,
    ScheduleKind,
    ToolRiskLevel,
    TurnBudget,
    TurnRequest,
    UserInputResponse,
)
from edge.jwt_auth import clamp_turn_budget_for_plan, verify_hs256_jwt
from runtime import AgentCloudRuntime
from runtime.extensions import ContentSafetyGuard
from services.files import is_image_file
from services.tools import MCPServerConfig


class CreateThreadBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    app_id: str | None = None
    title: str = "New Thread"
    permission_mode: PermissionMode = PermissionMode.DEFAULT
    metadata: dict[str, Any] = Field(default_factory=dict)


class UpdateModeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permission_mode: PermissionMode


class RunTurnBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=100_000)
    file_ids: list[str] = Field(default_factory=list)
    image_ids: list[str] = Field(default_factory=list)
    selected_refs: list[dict[str, str]] = Field(default_factory=list)
    implicit_context: ImplicitContextRef = Field(default_factory=ImplicitContextRef)
    permission_mode: PermissionMode | None = None
    budget: TurnBudget | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    model_override: str | None = None


class ApprovalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_id: str
    approved: bool
    scope: str = "once"
    reason: str = ""


class CompactBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preserve_tail_turns: int = Field(default=1, ge=0, le=20)
    use_llm: bool | None = None


class MemoryMutateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str = Field(pattern="^(add|patch|replace|remove|batch)$")
    content: str = ""
    old_text: str = ""
    operations: list[dict[str, Any]] = Field(default_factory=list)


class MemoryRollbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)


class WikiWriteBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    summary: str = ""
    content: str = Field(min_length=1, max_length=100_000)
    tags: list[str] = Field(default_factory=list)
    mode: str = Field(default="upsert", pattern="^(upsert|append)$")


class ReflectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: str
    turn_id: str | None = None


class SubmitUserInputBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_id: str
    answers: dict[str, list[str]] = Field(default_factory=dict)


class CreateScheduleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    schedule_kind: ScheduleKind
    schedule_expr: str = Field(min_length=1, max_length=128)
    prompt: str = Field(min_length=1, max_length=8000)
    timezone: str = Field(default="UTC", max_length=64)
    thread_id: str | None = None


class MountMCPBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=32)
    transport: str = Field(default="stdio", pattern="^(stdio|streamable-http)$")
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] | None = None
    url: str = ""
    headers: dict[str, str] | None = None
    risk_level: ToolRiskLevel = ToolRiskLevel.EXTERNAL
    tool_loading: str = Field(default="eager", pattern="^(eager|on-demand)$")
    expose_resources: bool = True
    startup_timeout_seconds: float = Field(default=20.0, gt=0.0, le=120.0)
    tool_call_timeout_seconds: float = Field(default=60.0, gt=0.0, le=300.0)


class UploadFileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=255)
    content: str = Field(min_length=1)
    content_type: str = "text/plain"


def _format_sse(event: ItemEvent) -> str:
    payload = event.model_dump(mode="json")
    return f"id: {event.seq}\nevent: {event.event_type.value}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_http_app(
    runtime: AgentCloudRuntime,
    *,
    allow_dev_default_actor: bool = False,
    jwt_secret: str | None = None,
    enable_content_safety: bool = True,
) -> FastAPI:
    """Create a standalone FastAPI app bound to AgentCloudRuntime."""
    effective_jwt_secret = (jwt_secret if jwt_secret is not None else os.getenv("AGENT_CLOUD_JWT_SECRET", "")).strip()
    safety_guard = ContentSafetyGuard() if enable_content_safety else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await runtime.start()
        try:
            yield
        finally:
            await runtime.close()

    app = FastAPI(title="agent-cloud", version="0.1.0", lifespan=lifespan)
    cors_raw = os.getenv(
        "AGENT_CLOUD_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000",
    )
    cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    def resolve_actor(
        request: Request,
        authorization: str | None = Header(default=None, alias="Authorization"),
        x_actor_user_id: str | None = Header(default=None, alias="X-Actor-User-Id"),
        x_actor_tenant_id: str | None = Header(default=None, alias="X-Actor-Tenant-Id"),
        x_actor_role: str | None = Header(default=None, alias="X-Actor-Role"),
    ) -> ActorScope:
        if effective_jwt_secret:
            auth_val = (authorization or "").strip()
            if not auth_val.startswith("Bearer "):
                raise HTTPException(status_code=401, detail="Missing Bearer JWT token.")
            try:
                claims = verify_hs256_jwt(auth_val[7:].strip(), effective_jwt_secret)
            except ValueError as exc:
                raise HTTPException(status_code=401, detail=str(exc)) from exc
            request.state.auth_plan = str(claims.get("plan") or "free")
            return ActorScope(
                tenant_id=str(claims.get("tenant_id") or "default"),
                user_id=str(claims["sub"]),
                role="user",
            )

        request.state.auth_plan = None
        user_id = (x_actor_user_id or "").strip()
        if not user_id:
            if allow_dev_default_actor:
                user_id = "dev-user"
            else:
                raise HTTPException(status_code=401, detail="Missing authoritative X-Actor-User-Id header.")
        role = x_actor_role if x_actor_role in {"user", "admin", "service"} else "user"
        return ActorScope(tenant_id=(x_actor_tenant_id or "default").strip() or "default", user_id=user_id, role=role)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "agent-cloud",
            "model": runtime.model.default_model,
            "tools": len(runtime.tools.list_specs()),
            "skills": len(runtime.skills.list_catalog()),
        }

    @app.get("/v1/tools")
    async def list_tools(actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        del actor
        return {"tools": [t.model_dump(mode="json") for t in runtime.tools.list_specs()]}

    @app.get("/v1/skills")
    async def list_skills(actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        del actor
        return {"skills": runtime.skills.list_catalog()}

    @app.post("/v1/files")
    async def upload_file(body: UploadFileBody, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        doc = runtime.documents.ingest_text(
            actor,
            filename=body.filename,
            text=body.content,
            content_type=body.content_type,
        )
        return {
            "file_id": doc.file_id,
            "filename": doc.filename,
            "char_count": doc.char_count,
            "sha256": doc.sha256,
        }

    @app.post("/v1/threads")
    async def create_thread(body: CreateThreadBody, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        thread = runtime.store.create_thread(
            actor,
            app_id=body.app_id or runtime.default_app_id,
            title=body.title,
            permission_mode=body.permission_mode,
            metadata=body.metadata,
        )
        return thread.model_dump(mode="json")

    @app.get("/v1/threads")
    async def list_threads(actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        return {"threads": [t.model_dump(mode="json") for t in runtime.store.list_threads(actor)]}

    @app.get("/v1/threads/{thread_id}")
    async def get_thread(thread_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        thread = runtime.store.get_thread(actor, thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="Thread not found.")
        turns = runtime.store.list_turns(actor, thread_id)
        return {
            "thread": thread.model_dump(mode="json"),
            "turns": [t.model_dump(mode="json") for t in turns],
        }

    @app.patch("/v1/threads/{thread_id}/permission-mode")
    async def update_permission_mode(
        thread_id: str,
        body: UpdateModeBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        thread = runtime.store.update_thread_permission_mode(actor, thread_id, body.permission_mode)
        if thread is None:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return thread.model_dump(mode="json")

    @app.post("/v1/threads/{thread_id}/turns")
    async def run_turn_sync(
        thread_id: str,
        body: RunTurnBody,
        request: Request,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        if safety_guard is not None:
            safety = safety_guard.check_input(body.message)
            if not safety.allowed:
                raise HTTPException(
                    status_code=400,
                    detail={"error": "content_safety_blocked", "rule": safety.matched_rule, "message": safety.reason},
                )
        thread = runtime.store.get_thread(actor, thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="Thread not found.")
        plan = getattr(request.state, "auth_plan", None)
        req = TurnRequest(
            actor=actor,
            thread_id=thread_id,
            app_id=thread.app_id,
            explicit_context=ExplicitContext(
                message=body.message,
                file_ids=body.file_ids,
                image_ids=body.image_ids,
                selected_refs=body.selected_refs,
            ),
            implicit_context=body.implicit_context,
            permission_mode=body.permission_mode,
            budget=clamp_turn_budget_for_plan(plan, body.budget),
            idempotency_key=body.idempotency_key,
            model_override=body.model_override,
        )
        result = await runtime.harness.run_turn(req)
        return result.model_dump(mode="json")

    @app.post("/v1/threads/{thread_id}/turns/stream")
    async def run_turn_stream(
        thread_id: str,
        body: RunTurnBody,
        request: Request,
        actor: ActorScope = Depends(resolve_actor),
    ) -> StreamingResponse:
        if safety_guard is not None:
            safety = safety_guard.check_input(body.message)
            if not safety.allowed:
                raise HTTPException(
                    status_code=400,
                    detail={"error": "content_safety_blocked", "rule": safety.matched_rule, "message": safety.reason},
                )
        thread = runtime.store.get_thread(actor, thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="Thread not found.")
        plan = getattr(request.state, "auth_plan", None)
        req = TurnRequest(
            actor=actor,
            thread_id=thread_id,
            app_id=thread.app_id,
            explicit_context=ExplicitContext(
                message=body.message,
                file_ids=body.file_ids,
                image_ids=body.image_ids,
                selected_refs=body.selected_refs,
            ),
            implicit_context=body.implicit_context,
            permission_mode=body.permission_mode,
            budget=clamp_turn_budget_for_plan(plan, body.budget),
            idempotency_key=body.idempotency_key,
            model_override=body.model_override,
        )

        async def _sse_generator():
            async for event in runtime.harness.run_turn_stream(req):
                yield _format_sse(event)

        return StreamingResponse(_sse_generator(), media_type="text/event-stream")

    @app.post("/v1/turns/{turn_id}/approval")
    async def resolve_approval_sync(
        turn_id: str,
        body: ApprovalBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        turn = runtime.store.get_turn(actor, turn_id)
        if turn is None:
            raise HTTPException(status_code=404, detail="Turn not found.")
        try:
            result = await runtime.harness.resolve_approval(
                actor=actor,
                resolution=ApprovalResolution(
                    approval_id=body.approval_id,
                    approved=body.approved,
                    scope="session" if body.scope == "session" else "once",
                    reason=body.reason,
                ),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return result.model_dump(mode="json")

    @app.post("/v1/turns/{turn_id}/approval/stream")
    async def resolve_approval_stream(
        turn_id: str,
        body: ApprovalBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> StreamingResponse:
        turn = runtime.store.get_turn(actor, turn_id)
        if turn is None:
            raise HTTPException(status_code=404, detail="Turn not found.")

        async def _sse_generator():
            async for event in runtime.harness.resolve_approval_stream(
                actor=actor,
                resolution=ApprovalResolution(
                    approval_id=body.approval_id,
                    approved=body.approved,
                    scope="session" if body.scope == "session" else "once",
                    reason=body.reason,
                ),
            ):
                yield _format_sse(event)

        return StreamingResponse(_sse_generator(), media_type="text/event-stream")

    @app.post("/v1/turns/{turn_id}/cancel")
    async def cancel_turn(turn_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        turn = runtime.store.get_turn(actor, turn_id)
        if turn is None:
            raise HTTPException(status_code=404, detail="Turn not found.")
        cancelled = runtime.harness.cancel_turn(turn_id)
        return {"turn_id": turn_id, "cancel_requested": cancelled}

    @app.get("/v1/plugins")
    async def list_plugins(actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        del actor
        return {"plugins": runtime.plugins.list_plugins()}

    @app.get("/v1/memory")
    async def get_memory(actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        files: dict[str, Any] = {}
        for target in ("USER.md", "MEMORY.md"):
            snap = runtime.memory.read(actor, target)
            files[target] = {
                "version": snap.version,
                "sha256": snap.sha256,
                "char_count": snap.char_count,
                "char_limit": snap.char_limit,
                "usage_percent": snap.usage_percent,
                "content": snap.content,
                "entries": [
                    {"entry_id": e.entry_id, "content": e.content, "updated_at": e.updated_at}
                    for e in snap.entries
                ],
                "revisions": runtime.memory.list_revisions(actor, target, limit=10),
            }
        return {"owner": actor.owner_key, "db_path": str(runtime.memory.db_path), "files": files}

    @app.post("/v1/memory/{target}/entries")
    async def mutate_memory(
        target: str,
        body: MemoryMutateBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        try:
            if body.action == "batch":
                snap = runtime.memory.mutate_batch(actor, target=target, operations=body.operations)
            else:
                snap = runtime.memory.mutate(
                    actor,
                    target=target,
                    action=body.action,  # type: ignore[arg-type]
                    content=body.content,
                    old_text=body.old_text,
                )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, KeyError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "name": snap.name,
            "version": snap.version,
            "char_count": snap.char_count,
            "char_limit": snap.char_limit,
            "usage_percent": snap.usage_percent,
            "entries": [{"entry_id": e.entry_id, "content": e.content} for e in snap.entries],
        }

    @app.post("/v1/memory/{target}/rollback")
    async def rollback_memory(
        target: str,
        body: MemoryRollbackBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        try:
            snap = runtime.memory.rollback(actor, target, body.version)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "name": snap.name,
            "version": snap.version,
            "char_count": snap.char_count,
            "usage_percent": snap.usage_percent,
            "content": snap.content,
        }

    @app.get("/v1/sessions/search")
    async def search_sessions(
        q: str = Query(min_length=1),
        thread_id: str | None = Query(default=None),
        limit: int = Query(default=8, ge=1, le=30),
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        hits = runtime.store.search_turns_fts(actor, query=q, thread_id=thread_id, limit=limit)
        return {"query": q, "hit_count": len(hits), "hits": hits}

    @app.get("/v1/mcp/servers")
    async def list_mcp_servers(actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        del actor
        return {"servers": runtime.mcp_gateway.list_servers()}

    @app.post("/v1/mcp/servers")
    async def mount_mcp_server(body: MountMCPBody, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        del actor
        cfg = MCPServerConfig(
            name=body.name,
            transport=body.transport,  # type: ignore[arg-type]
            command=body.command,
            args=body.args,
            env=body.env,
            url=body.url,
            headers=body.headers,
            risk_level=body.risk_level,
            tool_loading=body.tool_loading,  # type: ignore[arg-type]
            expose_resources=body.expose_resources,
            startup_timeout_seconds=body.startup_timeout_seconds,
            tool_call_timeout_seconds=body.tool_call_timeout_seconds,
            fail_on_startup_error=True,
        )
        try:
            specs = await runtime.mcp_gateway.mount_server(cfg)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Failed to connect MCP server {body.name!r}: {exc}") from exc
        return {
            "mounted": body.name,
            "tools": [s.model_dump(mode="json") for s in specs],
            "servers": runtime.mcp_gateway.list_servers(),
        }

    @app.delete("/v1/mcp/servers/{name}")
    async def unmount_mcp_server(name: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        del actor
        removed = await runtime.mcp_gateway.unmount_server(name)
        if not removed:
            raise HTTPException(status_code=404, detail=f"MCP server {name!r} not mounted.")
        return {"unmounted": name, "servers": runtime.mcp_gateway.list_servers()}

    @app.get("/v1/threads/{thread_id}/todos")
    async def get_todos(thread_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        if runtime.store.get_thread(actor, thread_id) is None:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread_id": thread_id, "todos": [t.model_dump(mode="json") for t in runtime.store.get_todos(actor, thread_id)]}

    @app.post("/v1/threads/{thread_id}/compact")
    async def compact_thread(
        thread_id: str,
        body: CompactBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        try:
            rec = await runtime.harness.compact_thread_now(
                actor,
                thread_id,
                preserve_tail_turns=body.preserve_tail_turns,
                use_llm=body.use_llm,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "thread_id": thread_id,
            "compacted": rec is not None,
            "compaction": rec.model_dump(mode="json") if rec is not None else None,
        }

    @app.get("/v1/threads/{thread_id}/events")
    async def replay_events(
        thread_id: str,
        after_seq: int = Query(default=0, ge=0),
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        thread = runtime.store.get_thread(actor, thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="Thread not found.")
        events = runtime.store.list_events(actor, thread_id, after_seq=after_seq)
        return {"thread_id": thread_id, "events": [e.model_dump(mode="json") for e in events]}

    @app.get("/v1/threads/{thread_id}/audit")
    async def list_audit(thread_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        thread = runtime.store.get_thread(actor, thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="Thread not found.")
        return {"thread_id": thread_id, "audit": runtime.store.list_audit_events(actor, thread_id)}

    @app.post("/v1/files/upload")
    async def upload_multimodal_file(
        file: UploadFile = File(...),
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        filename = file.filename or "upload.bin"
        content_type = file.content_type or ""
        raw = await file.read()
        if is_image_file(filename, content_type):
            try:
                ref = runtime.attachments.ingest_image(actor, filename=filename, data=raw)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return {"kind": "image", **ref.model_dump(mode="json")}

        doc = runtime.documents.ingest_file(actor, filename=filename, data=raw, content_type=content_type)
        return {
            "kind": "document",
            "file_id": doc.file_id,
            "filename": doc.filename,
            "content_type": doc.content_type,
            "char_count": doc.char_count,
            "parse_status": doc.parse_status,
            "page_count": doc.page_count,
            "warnings": doc.warnings,
            "sha256": doc.sha256,
        }

    @app.get("/v1/images/{attachment_id}")
    async def get_image_metadata(
        attachment_id: str,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        ref = runtime.attachments.get_ref(actor, attachment_id)
        if ref is None:
            raise HTTPException(status_code=404, detail="Image attachment not found.")
        return ref.model_dump(mode="json")

    @app.get("/v1/wiki")
    async def inspect_wiki(actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        domains = runtime.wiki.list_domains(actor)
        pages = runtime.wiki.list_pages(actor)
        return {
            "db_path": str(runtime.wiki.db_path),
            "wiki_dir": str(runtime.wiki.wiki_dir(actor)),
            "max_domains": runtime.wiki.max_domains,
            "domains": domains,
            "pages": [
                {
                    "domain": p.domain,
                    "slug": p.slug,
                    "page_key": p.page_key,
                    "title": p.title,
                    "summary": p.summary,
                    "tags": p.tags,
                    "version": p.version,
                    "updated_at": p.updated_at,
                }
                for p in pages
            ],
            "index_markdown": runtime.wiki.read_index_markdown(actor),
            "log_tail": runtime.wiki.read_log_markdown(actor, tail_lines=20),
        }

    @app.get("/v1/wiki/search")
    async def search_wiki(
        q: str = Query(min_length=1),
        domain: str | None = Query(default=None),
        limit: int = Query(default=8, ge=1, le=20),
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        hits = runtime.wiki.search(actor, query=q, domain=domain, limit=limit)
        return {"query": q, "domain": domain, "hits": hits}

    @app.get("/v1/wiki/pages/{domain}/{slug}")
    async def get_wiki_page(
        domain: str,
        slug: str,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        page = runtime.wiki.read_page(actor, domain=domain, slug=slug)
        if page is None:
            raise HTTPException(status_code=404, detail=f"Wiki page '{domain}/{slug}' not found.")
        return {
            "domain": page.domain,
            "slug": page.slug,
            "page_key": page.page_key,
            "title": page.title,
            "summary": page.summary,
            "content": page.content,
            "tags": page.tags,
            "sources": page.sources,
            "version": page.version,
            "sha256": page.sha256,
            "updated_at": page.updated_at,
            "revisions": runtime.wiki.list_revisions(actor, domain=domain, slug=slug, limit=10),
        }

    @app.post("/v1/wiki/pages/{domain}/{slug}")
    async def upsert_wiki_page(
        domain: str,
        slug: str,
        body: WikiWriteBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        try:
            page = runtime.wiki.write_page(
                actor,
                domain=domain,
                slug=slug,
                title=body.title,
                summary=body.summary,
                content=body.content,
                tags=body.tags,
                source="http_api",
                mode="append" if body.mode == "append" else "upsert",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "domain": page.domain,
            "slug": page.slug,
            "page_key": page.page_key,
            "title": page.title,
            "version": page.version,
            "sha256": page.sha256,
        }

    @app.post("/v1/wiki/pages/{domain}/{slug}/rollback")
    async def rollback_wiki_page(
        domain: str,
        slug: str,
        body: MemoryRollbackBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        try:
            page = runtime.wiki.rollback_page(actor, domain=domain, slug=slug, target_version=body.version)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "domain": page.domain,
            "slug": page.slug,
            "page_key": page.page_key,
            "version": page.version,
            "sha256": page.sha256,
        }

    @app.get("/v1/memory/reflections")
    async def list_reflections(
        limit: int = Query(default=10, ge=1, le=50),
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        reports = runtime.reflector.recent_reports(actor, limit=limit) if runtime.reflector else []
        return {
            "enabled": bool(runtime.reflector and runtime.reflector.enabled),
            "reports": reports,
        }

    @app.post("/v1/memory/reflect")
    async def trigger_reflection(
        body: ReflectBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        if runtime.reflector is None:
            raise HTTPException(status_code=400, detail="Memory reflector is not initialized.")
        thread = runtime.store.get_thread(actor, body.thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="Thread not found.")
        turns = runtime.store.list_turns(actor, body.thread_id)
        target_turn = None
        if body.turn_id:
            target_turn = next((t for t in turns if t.turn_id == body.turn_id), None)
        elif turns:
            target_turn = turns[-1]
        if target_turn is None:
            raise HTTPException(status_code=404, detail="No turn found to reflect on.")
        report = await runtime.reflector.reflect_now(
            actor=actor,
            thread_id=target_turn.thread_id,
            turn_id=target_turn.turn_id,
            user_message=target_turn.user_message,
            reply=target_turn.reply,
        )
        return {
            "turn_id": report.turn_id,
            "thread_id": report.thread_id,
            "status": report.status,
            "user_ops": report.user_ops,
            "memory_ops": report.memory_ops,
            "wiki_pages_updated": report.wiki_pages_updated,
            "errors": report.errors,
        }

    @app.post("/v1/turns/{turn_id}/input")
    async def submit_user_input_sync(
        turn_id: str,
        body: SubmitUserInputBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        del turn_id
        try:
            result = await runtime.harness.resolve_user_input(
                actor=actor,
                response=UserInputResponse(input_id=body.input_id, answers=body.answers),
            )
        except PermissionError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return result.model_dump(mode="json")

    @app.post("/v1/turns/{turn_id}/input/stream")
    async def submit_user_input_stream(
        turn_id: str,
        body: SubmitUserInputBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> StreamingResponse:
        del turn_id
        loaded = runtime.store.get_pending_user_input(actor, body.input_id)
        if loaded is None:
            raise HTTPException(status_code=404, detail="Pending user input not found.")

        async def _sse_generator():
            async for event in runtime.harness.resolve_user_input_stream(
                actor=actor,
                response=UserInputResponse(input_id=body.input_id, answers=body.answers),
            ):
                yield _format_sse(event)

        return StreamingResponse(_sse_generator(), media_type="text/event-stream")

    @app.get("/v1/schedules")
    async def list_schedules(actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        jobs = runtime.schedules.list_jobs(actor)
        return {"schedules": [j.model_dump(mode="json") for j in jobs]}

    @app.post("/v1/schedules")
    async def create_schedule(
        body: CreateScheduleBody,
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        try:
            job = runtime.schedules.create_job(
                actor,
                name=body.name,
                schedule_kind=body.schedule_kind,
                schedule_expr=body.schedule_expr,
                prompt=body.prompt,
                timezone_name=body.timezone,
                thread_id=body.thread_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return job.model_dump(mode="json")

    @app.post("/v1/schedules/{job_id}/pause")
    async def pause_schedule(job_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        job = runtime.schedules.set_enabled(actor, job_id, enabled=False)
        if job is None:
            raise HTTPException(status_code=404, detail="Scheduled job not found.")
        return job.model_dump(mode="json")

    @app.post("/v1/schedules/{job_id}/resume")
    async def resume_schedule(job_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        job = runtime.schedules.set_enabled(actor, job_id, enabled=True)
        if job is None:
            raise HTTPException(status_code=404, detail="Scheduled job not found.")
        return job.model_dump(mode="json")

    @app.post("/v1/schedules/{job_id}/run")
    async def run_schedule_now(job_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        try:
            return await runtime.scheduler.run_job_now(actor, job_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/v1/schedules/{job_id}")
    async def delete_schedule(job_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        deleted = runtime.schedules.delete_job(actor, job_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Scheduled job not found.")
        return {"deleted": True, "job_id": job_id}

    @app.get("/v1/inbox")
    async def list_inbox(
        unread_only: bool = Query(default=False),
        limit: int = Query(default=20, ge=1, le=100),
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        items = runtime.schedules.list_inbox(actor, unread_only=unread_only, limit=limit)
        return {"items": [i.model_dump(mode="json") for i in items]}

    @app.post("/v1/inbox/{item_id}/read")
    async def mark_inbox_read(item_id: str, actor: ActorScope = Depends(resolve_actor)) -> dict[str, Any]:
        ok = runtime.schedules.mark_inbox_read(actor, item_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Inbox item not found.")
        return {"read": True, "item_id": item_id}

    @app.get("/v1/inbox/ranked")
    async def list_ranked_inbox(
        limit: int = Query(default=3, ge=1, le=20),
        unread_only: bool = Query(default=True),
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        if runtime.inbox_ranker is None:
            items = runtime.schedules.list_inbox(actor, unread_only=unread_only, limit=limit)
            return {"items": [i.model_dump(mode="json") for i in items], "ranked": False}
        items = runtime.inbox_ranker.rank_today_inbox(actor, limit=limit, unread_only=unread_only)
        return {"items": items, "ranked": True}

    @app.post("/v1/inbox/{item_id}/feedback")
    async def submit_inbox_feedback(
        item_id: str,
        payload: dict[str, Any],
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        action = str(payload.get("action") or "").strip().lower()
        if action not in {"useful", "too_shallow", "dismiss", "mute"}:
            raise HTTPException(status_code=422, detail="action must be useful|too_shallow|dismiss|mute")
        note = str(payload.get("note") or "")
        if runtime.inbox_ranker is not None:
            res = runtime.inbox_ranker.apply_feedback(
                actor,
                item_id=item_id,
                action=action,  # type: ignore[arg-type]
                note=note,
            )
            if res is None:
                raise HTTPException(status_code=404, detail="Inbox item not found.")
            return res
        updated = runtime.schedules.record_inbox_feedback(
            actor,
            item_id,
            action=action,  # type: ignore[arg-type]
            note=note,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Inbox item not found.")
        return {"item": updated.model_dump(mode="json")}

    @app.post("/v1/inbox/clip")
    async def submit_async_clip(
        payload: dict[str, Any],
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        if runtime.async_clip is None:
            raise HTTPException(status_code=503, detail="AsyncClipExtension is not enabled.")
        title = str(payload.get("title") or "").strip() or "Untitled Clip"
        raw_text = str(payload.get("raw_text") or payload.get("content") or "").strip()
        if not raw_text:
            raise HTTPException(status_code=422, detail="raw_text/content is required.")
        source_url = str(payload.get("source_url") or "")
        topic_tag = str(payload.get("topic_tag") or "clip")
        return runtime.async_clip.enqueue_clip(
            actor,
            title=title,
            raw_text=raw_text,
            source_url=source_url,
            topic_tag=topic_tag,
        )

    @app.get("/v1/inbox/clips")
    async def list_async_clips(
        limit: int = Query(default=20, ge=1, le=100),
        actor: ActorScope = Depends(resolve_actor),
    ) -> dict[str, Any]:
        if runtime.async_clip is None:
            return {"items": []}
        return {"items": runtime.async_clip.list_clips(actor, limit=limit)}

    return app


def create_app_from_env() -> FastAPI:
    """ASGI factory for `uvicorn edge.http_api:create_app_from_env --factory`."""
    data_dir = os.getenv("AGENT_CLOUD_DATA_DIR") or None
    allow_dev = os.getenv("AGENT_CLOUD_ALLOW_DEV_ACTOR", "false").lower() == "true"
    workspace_root = os.getenv("AGENT_CLOUD_WORKSPACE_ROOT") or None
    use_llm_compaction = os.getenv("AGENT_CLOUD_LLM_COMPACTION", "true").lower() == "true"
    runtime = AgentCloudRuntime.create(
        data_dir=data_dir,
        workspace_root=workspace_root,
        use_llm_compaction=use_llm_compaction,
    )
    return create_http_app(runtime, allow_dev_default_actor=allow_dev)
