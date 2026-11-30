"""Domain-agnostic built-in Agent OS tools: read_document, memory (Hermes), session_search (FTS5), load_skill."""

from __future__ import annotations

import json
from typing import Any

from contracts import ToolExecutionResult, ToolRiskLevel, ToolSpec, UICardBlock
from services.files import DocumentService, ImageAttachmentStore, describe_image_with_vision_model
from services.memory import ExternalMemoryProvider, FileMemoryService, WikiMemoryService
from services.model import ModelProvider
from services.scheduler import ScheduleStore
from services.skills import SkillRegistry
from services.storage import ThreadStore

from .registry import ToolContext, ToolRegistry

_READ_MAX_CONTENT = 2000


def register_builtin_tools(
    registry: ToolRegistry,
    *,
    documents: DocumentService,
    memory: FileMemoryService,
    skills: SkillRegistry,
    store: ThreadStore | None = None,
    external_memory: ExternalMemoryProvider | None = None,
    wiki: WikiMemoryService | None = None,
    attachments: ImageAttachmentStore | None = None,
    vision_model: ModelProvider | None = None,
    schedules: ScheduleStore | None = None,
) -> None:
    """Register domain-agnostic OS tools into ToolRegistry."""

    # 1. read_document (READ_ONLY)
    registry.register(
        ToolSpec(
            name="read_document",
            description=(
                "Inspect an uploaded or spilled document owned by the current user. "
                "Supports mode='read' (paginated window with offset/max_chars), "
                "mode='find' (search excerpts), or mode='catalog' (section offsets)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "file_id": {"type": "string", "description": "Uploaded or spilled document ID."},
                    "mode": {"type": "string", "enum": ["read", "find", "catalog"], "default": "read"},
                    "offset": {"type": "integer", "minimum": 0, "default": 0},
                    "max_chars": {"type": "integer", "minimum": 200, "maximum": 12000, "default": 4000},
                    "query": {"type": "string", "description": "Search term when mode='find'."},
                },
                "required": ["file_id"],
            },
            risk_level=ToolRiskLevel.READ_ONLY,
            source="builtin",
        ),
        lambda ctx, args: _handle_read_document(documents, ctx, args),
    )

    # 2. Hermes curated `memory` tool (add / patch / replace / remove / batch)
    registry.register(
        ToolSpec(
            name="memory",
            description=(
                "Curate persistent cross-session memory stored in SQLite + Markdown (target='user' for USER.md, "
                "target='memory' for MEMORY.md). Supports action='add'|'patch'|'replace'|'remove'|'batch'. "
                "Subject to strict character caps; consolidate/remove entries if full. Writes persist immediately "
                "and load into the frozen system snapshot on the next new thread."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["user", "memory"]},
                    "action": {"type": "string", "enum": ["add", "patch", "replace", "remove", "batch"]},
                    "content": {"type": "string", "description": "New entry text or replacement text."},
                    "old_text": {"type": "string", "description": "Unique substring or entry_id to patch/replace/remove."},
                    "operations": {
                        "type": "array",
                        "description": "List of ops when action='batch'.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "action": {"type": "string", "enum": ["add", "patch", "replace", "remove"]},
                                "content": {"type": "string"},
                                "old_text": {"type": "string"},
                            },
                            "required": ["action"],
                        },
                    },
                },
                "required": ["target", "action"],
            },
            risk_level=ToolRiskLevel.MUTATING,
            source="builtin",
        ),
        lambda ctx, args: _handle_curated_memory(memory, ctx, args),
    )

    # 3. Backwards-compatible memory_read & memory_write tools
    registry.register(
        ToolSpec(
            name="memory_read",
            description="Read the live SQLite-backed memory file (USER.md or MEMORY.md) with capacity percentage.",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "enum": ["USER.md", "MEMORY.md", "user", "memory"], "default": "MEMORY.md"},
                },
                "required": ["name"],
            },
            risk_level=ToolRiskLevel.READ_ONLY,
            source="builtin",
        ),
        lambda ctx, args: _handle_memory_read(memory, ctx, args),
    )

    registry.register(
        ToolSpec(
            name="memory_write",
            description="Persist durable user preferences or long-term memory into USER.md or MEMORY.md.",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "enum": ["USER.md", "MEMORY.md", "user", "memory"]},
                    "content": {"type": "string", "minLength": 1},
                    "mode": {"type": "string", "enum": ["append", "replace"], "default": "append"},
                },
                "required": ["name", "content"],
            },
            risk_level=ToolRiskLevel.MUTATING,
            source="builtin",
        ),
        lambda ctx, args: _handle_memory_write(memory, ctx, args),
    )

    # 4. Hermes `session_search` tool (4-mode SQLite FTS5 cross-session recall)
    if store is not None:
        registry.register(
            ToolSpec(
                name="session_search",
                description=(
                    "Search or inspect past conversations persisted in SQLite FTS5 (owner-scoped, excludes subagents). "
                    "Mode inferred from args: query -> DISCOVERY across threads; query + thread_id -> search inside thread; "
                    "thread_id alone -> READ bounded turns of that thread; no args -> BROWSE recent threads."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Keywords or phrase to recall from past sessions."},
                        "thread_id": {"type": "string", "description": "Optional specific thread ID to read or search within."},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
                    },
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="builtin",
            ),
            lambda ctx, args: _handle_session_search(store, external_memory, ctx, args),
        )

    # 5. load_skill (READ_ONLY)
    registry.register(
        ToolSpec(
            name="load_skill",
            description="Load an allowlisted SKILL.md instruction package or one of its declared reference files.",
            input_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill name from the available catalog."},
                    "reference": {"type": "string", "description": "Optional allowlisted reference path under references/."},
                },
                "required": ["name"],
            },
            risk_level=ToolRiskLevel.READ_ONLY,
            source="builtin",
        ),
        lambda ctx, args: _handle_load_skill(skills, ctx, args),
    )

    # 7. LLM Wiki tools (wiki_search, wiki_read, wiki_write)
    if wiki is not None:
        registry.register(
            ToolSpec(
                name="wiki_search",
                description=(
                    "Search the user's structured LLM Wiki knowledge vault across domain folders "
                    "(SQLite FTS5 + CJK fallback). Optionally filter by domain."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 1},
                        "domain": {"type": "string", "description": "Optional domain folder filter."},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 8},
                    },
                    "required": ["query"],
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="builtin",
            ),
            lambda ctx, args: _handle_wiki_search(wiki, ctx, args),
        )
        registry.register(
            ToolSpec(
                name="wiki_read",
                description="Read a specific wiki page (`domain` + `slug`) or list domains/pages when omitted.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "domain": {"type": "string", "description": "Domain folder slug (omit to list all domains)."},
                        "slug": {"type": "string", "description": "Page slug inside the domain (omit to list pages in domain)."},
                    },
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="builtin",
            ),
            lambda ctx, args: _handle_wiki_read(wiki, ctx, args),
        )
        registry.register(
            ToolSpec(
                name="wiki_write",
                description=(
                    "Create, update, or append a structured Markdown page in the user's LLM Wiki vault "
                    "(dual-written to SQLite + wiki/<domain>/<slug>.md with automatic INDEX.md & LOG.md updates)."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "domain": {"type": "string", "minLength": 1, "description": "Existing or new lowercase domain slug."},
                        "slug": {"type": "string", "minLength": 1, "description": "Topic slug inside the domain."},
                        "title": {"type": "string", "minLength": 1},
                        "summary": {"type": "string", "description": "One-line summary for INDEX.md."},
                        "content": {"type": "string", "minLength": 1, "description": "Markdown body."},
                        "tags": {"type": "array", "items": {"type": "string"}},
                        "mode": {"type": "string", "enum": ["upsert", "append"], "default": "upsert"},
                    },
                    "required": ["domain", "slug", "title", "content"],
                },
                risk_level=ToolRiskLevel.MUTATING,
                source="builtin",
            ),
            lambda ctx, args: _handle_wiki_write(wiki, ctx, args),
        )

    # 8. view_image (DSH/Codex durable attachment inspection + auxiliary vision fallback)
    if attachments is not None:
        registry.register(
            ToolSpec(
                name="view_image",
                description=(
                    "Inspect a durable image attachment by `attachment_id`. Returns cached or freshly extracted "
                    "structured visual analysis via the auxiliary vision model when configured, or explicit image metadata."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "attachment_id": {"type": "string", "minLength": 1},
                        "question": {
                            "type": "string",
                            "description": "Optional focused visual question for the vision analyzer.",
                        },
                    },
                    "required": ["attachment_id"],
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="builtin",
            ),
            lambda ctx, args: _handle_view_image(attachments, documents, vision_model, ctx, args),
        )

    # 9. ask_user (Codex `request_user_input` structured interactive question pause)
    registry.register(
        ToolSpec(
            name="ask_user",
            description=(
                "Pause the turn and ask the user 1-3 concise structured questions with selectable options "
                "(plus optional free-text write-in) when requirements or preferences are genuinely ambiguous. "
                "The user's answers will resume this exact turn."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "questions": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 3,
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string", "minLength": 1},
                                "header": {"type": "string"},
                                "question": {"type": "string", "minLength": 1},
                                "is_other": {"type": "boolean", "default": True},
                                "is_secret": {"type": "boolean", "default": False},
                                "multi_select": {"type": "boolean", "default": False},
                                "options": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "label": {"type": "string", "minLength": 1},
                                            "description": {"type": "string"},
                                        },
                                        "required": ["label"],
                                    },
                                },
                            },
                            "required": ["id", "question"],
                        },
                    }
                },
                "required": ["questions"],
            },
            risk_level=ToolRiskLevel.READ_ONLY,
            source="builtin",
            parallel_safe=False,
        ),
        lambda ctx, args: ToolExecutionResult(
            call_id="",
            tool_name="ask_user",
            ok=False,
            error="ask_user must be intercepted by AgentHarness interactive loop.",
            model_view=json.dumps({"ok": False, "error": "ask_user requires harness interception"}),
        ),
    )

    # 10. emit_card (structured UI card for Personal Agent frontends: plan, checklist, comparison, summary)
    registry.register(
        ToolSpec(
            name="emit_card",
            description=(
                "Emit a structured UI card rendered natively by Web/Mobile clients alongside your reply "
                "(e.g., card_type='plan', 'checklist', 'comparison', 'milestone', 'summary')."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "card_type": {"type": "string", "minLength": 1},
                    "title": {"type": "string", "minLength": 1},
                    "summary": {"type": "string"},
                    "data": {"type": "object"},
                    "actions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "action": {"type": "string"},
                            },
                        },
                    },
                },
                "required": ["card_type", "title"],
            },
            risk_level=ToolRiskLevel.READ_ONLY,
            source="builtin",
        ),
        lambda ctx, args: _handle_emit_card(ctx, args),
    )

    # 11. schedule_task (Hermes `cronjob` tool for proactive reminders, recurring plans, and heartbeats)
    if schedules is not None:
        registry.register(
            ToolSpec(
                name="schedule_task",
                description=(
                    "Manage proactive scheduled tasks, one-shot reminders, cron jobs, or periodic heartbeats "
                    "for the current user. Supports action='create' | 'list' | 'pause' | 'resume' | 'delete'. "
                    "schedule_kind: 'interval' ('30m','2h','1d'), 'cron' ('0 9 * * *'), 'once' (ISO timestamp), "
                    "or 'heartbeat' ('6h','1d' — replies HEARTBEAT_OK when nothing needs user attention)."
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "action": {"type": "string", "enum": ["create", "list", "pause", "resume", "delete"]},
                        "job_id": {"type": "string", "description": "Required for pause/resume/delete."},
                        "name": {"type": "string", "description": "Short task title for action='create'."},
                        "schedule_kind": {"type": "string", "enum": ["interval", "cron", "once", "heartbeat"]},
                        "schedule_expr": {"type": "string", "description": "Duration ('30m','1d'), 5-field cron ('0 9 * * *'), or ISO time."},
                        "prompt": {"type": "string", "description": "Instruction the agent will execute when triggered."},
                        "timezone": {"type": "string", "default": "UTC", "description": "Pinned IANA timezone e.g. 'Asia/Shanghai'."},
                    },
                    "required": ["action"],
                },
                risk_level=ToolRiskLevel.MUTATING,
                source="builtin",
                parallel_safe=False,
            ),
            lambda ctx, args: _handle_schedule_task(schedules, ctx, args),
        )


def _handle_read_document(documents: DocumentService, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    file_id = str(args.get("file_id", "")).strip()
    mode = str(args.get("mode", "read")).strip()
    if mode == "catalog":
        loaded = documents.get_document(ctx.actor, file_id)
        if loaded is None:
            payload: dict[str, Any] = {"ok": False, "error": f"Document {file_id!r} not found."}
        else:
            doc, text = loaded
            sections = documents.build_catalog(text)
            payload = {
                "ok": True,
                "file_id": doc.file_id,
                "filename": doc.filename,
                "total_chars": len(text),
                "complete": False,
                "coverage": "catalog_only",
                "sections": [
                    {"section_id": s.section_id, "title": s.title, "offset": s.offset, "length": s.length}
                    for s in sections
                ],
            }
    elif mode == "find":
        payload = documents.find_in_document(ctx.actor, file_id, query=str(args.get("query", "")))
    else:
        payload = documents.read_window(
            ctx.actor,
            file_id,
            offset=int(args.get("offset", 0)),
            max_chars=int(args.get("max_chars", 4000)),
        )

    ok = bool(payload.get("ok"))
    has_more = bool(payload.get("has_more", False))
    next_offset = payload.get("next_offset")
    return ToolExecutionResult(
        call_id="",
        tool_name="read_document",
        ok=ok,
        error=payload.get("error"),
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={
            "tool": "read_document",
            "ok": ok,
            "file_id": file_id,
            "mode": mode,
            "coverage": payload.get("coverage"),
            "has_more": has_more,
            "next_offset": next_offset,
        },
        truncated=has_more,
        has_more=has_more,
        next_offset=next_offset if isinstance(next_offset, int) else None,
        source_refs=[{"kind": "document", "file_id": file_id, "offset": payload.get("offset", 0)}] if ok else [],
    )


def _handle_curated_memory(memory: FileMemoryService, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    target = str(args.get("target", "")).strip()
    action = str(args.get("action", "")).strip()
    if action == "batch":
        snap = memory.mutate_batch(ctx.actor, target=target, operations=list(args.get("operations") or []))
    else:
        snap = memory.mutate(
            ctx.actor,
            target=target,
            action=action,  # type: ignore[arg-type]
            content=str(args.get("content", "")),
            old_text=str(args.get("old_text", "")),
        )
    payload = {
        "ok": True,
        "name": snap.name,
        "action": action,
        "version": snap.version,
        "char_count": snap.char_count,
        "char_limit": snap.char_limit,
        "usage_percent": snap.usage_percent,
        "entry_count": len(snap.entries),
        "note": "Persisted to SQLite & Markdown immediately; frozen system prompt updates on next new thread.",
    }
    return ToolExecutionResult(
        call_id="",
        tool_name="memory",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={
            "tool": "memory",
            "ok": True,
            "name": snap.name,
            "action": action,
            "version": snap.version,
            "usage_percent": snap.usage_percent,
        },
    )


def _handle_memory_read(memory: FileMemoryService, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    name = str(args.get("name", "MEMORY.md"))
    snap = memory.read(ctx.actor, name)
    payload = {
        "ok": True,
        "name": snap.name,
        "version": snap.version,
        "sha256": snap.sha256,
        "char_count": snap.char_count,
        "char_limit": snap.char_limit,
        "usage_percent": snap.usage_percent,
        "content": snap.content,
    }
    return ToolExecutionResult(
        call_id="",
        tool_name="memory_read",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "memory_read", "ok": True, "name": snap.name, "version": snap.version, "usage_percent": snap.usage_percent},
    )


def _handle_memory_write(memory: FileMemoryService, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    name = str(args.get("name", "MEMORY.md"))
    content = str(args.get("content", ""))
    mode = str(args.get("mode", "append"))
    snap = memory.write(ctx.actor, name, content, mode=mode)
    payload = {
        "ok": True,
        "name": snap.name,
        "version": snap.version,
        "sha256": snap.sha256,
        "mode": mode,
        "usage_percent": snap.usage_percent,
    }
    return ToolExecutionResult(
        call_id="",
        tool_name="memory_write",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "memory_write", "ok": True, "name": snap.name, "version": snap.version, "mode": mode},
    )


async def _handle_session_search(
    store: ThreadStore,
    external_memory: ExternalMemoryProvider | None,
    ctx: ToolContext,
    args: dict[str, Any],
) -> ToolExecutionResult:
    query = str(args.get("query") or "").strip()
    thread_id = str(args.get("thread_id") or "").strip() or None
    limit = max(1, min(int(args.get("limit", 6)), 20))

    if query:
        mode = "search_in_session" if thread_id else "discovery"
        hits = store.search_turns_fts(ctx.actor, query=query, thread_id=thread_id, limit=limit)
        ext_hits: list[dict[str, Any]] = []
        if external_memory is not None and not thread_id:
            try:
                ext_hits = await external_memory.search(ctx.actor, query, limit=min(limit, 5))
            except Exception:
                ext_hits = []
        payload: dict[str, Any] = {
            "ok": True,
            "mode": mode,
            "query": query,
            "hit_count": len(hits),
            "hits": hits,
        }
        if ext_hits:
            payload["external_memory_hits"] = ext_hits
    elif thread_id:
        mode = "read"
        thread = store.get_thread(ctx.actor, thread_id)
        if thread is None:
            err = f"Thread {thread_id!r} not found or not owned by caller."
            return ToolExecutionResult(
                call_id="",
                tool_name="session_search",
                ok=False,
                error=err,
                model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
                ui_view={"tool": "session_search", "ok": False, "mode": mode, "error": err},
            )
        turns = store.list_turns(ctx.actor, thread_id)[-limit:]
        payload = {
            "ok": True,
            "mode": mode,
            "thread_id": thread.thread_id,
            "title": thread.title,
            "turns": [
                {
                    "turn_id": t.turn_id,
                    "status": t.status.value,
                    "user_message": t.user_message[:_READ_MAX_CONTENT],
                    "reply": t.reply[:_READ_MAX_CONTENT],
                    "created_at": t.created_at.isoformat(),
                }
                for t in turns
            ],
        }
    else:
        mode = "browse"
        threads = [t for t in store.list_threads(ctx.actor, limit=limit + 5) if t.app_id != "subagent"][:limit]
        payload = {
            "ok": True,
            "mode": mode,
            "threads": [
                {
                    "thread_id": t.thread_id,
                    "title": t.title,
                    "app_id": t.app_id,
                    "updated_at": t.updated_at.isoformat(),
                }
                for t in threads
            ],
        }

    return ToolExecutionResult(
        call_id="",
        tool_name="session_search",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "session_search", "ok": True, "mode": mode, "count": len(payload.get("hits") or payload.get("turns") or payload.get("threads") or [])},
    )


def _handle_load_skill(skills: SkillRegistry, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    del ctx
    name = str(args.get("name", "")).strip()
    ref = args.get("reference")
    if ref:
        payload = skills.load_reference(name, str(ref))
        ok = bool(payload.get("ok"))
        return ToolExecutionResult(
            call_id="",
            tool_name="load_skill",
            ok=ok,
            error=str(payload["error"]) if not ok else None,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "load_skill", "ok": ok, "skill": name, "reference": str(ref)},
            truncated=bool(payload.get("truncated", False)),
        )
    skill = skills.load_skill(name)
    if skill is None:
        err = f"Skill {name!r} not found."
        return ToolExecutionResult(
            call_id="",
            tool_name="load_skill",
            ok=False,
            error=err,
            model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
            ui_view={"tool": "load_skill", "ok": False, "skill": name},
        )
    payload = {
        "ok": True,
        "name": skill.name,
        "description": skill.description,
        "sha256": skill.sha256,
        "references": skill.references,
        "instructions": skill.body,
    }
    return ToolExecutionResult(
        call_id="",
        tool_name="load_skill",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "load_skill", "ok": True, "skill": skill.name, "sha256": skill.sha256},
    )


def _handle_wiki_search(wiki: WikiMemoryService, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    query = str(args.get("query", "")).strip()
    domain = str(args.get("domain", "")).strip() or None
    limit = int(args.get("limit", 8))
    hits = wiki.search(ctx.actor, query=query, domain=domain, limit=limit)
    payload = {"ok": True, "query": query, "domain": domain, "hit_count": len(hits), "hits": hits}
    return ToolExecutionResult(
        call_id="",
        tool_name="wiki_search",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "wiki_search", "ok": True, "query": query, "hit_count": len(hits)},
    )


def _handle_wiki_read(wiki: WikiMemoryService, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    domain = str(args.get("domain", "")).strip()
    slug = str(args.get("slug", "")).strip()
    if not domain:
        domains = wiki.list_domains(ctx.actor)
        payload: dict[str, Any] = {"ok": True, "mode": "list_domains", "domains": domains}
        return ToolExecutionResult(
            call_id="",
            tool_name="wiki_read",
            ok=True,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "wiki_read", "ok": True, "mode": "list_domains", "count": len(domains)},
        )
    if not slug:
        pages = wiki.list_pages(ctx.actor, domain=domain)
        payload = {
            "ok": True,
            "mode": "list_pages",
            "domain": domain,
            "pages": [
                {"slug": p.slug, "title": p.title, "summary": p.summary, "version": p.version, "updated_at": p.updated_at}
                for p in pages
            ],
        }
        return ToolExecutionResult(
            call_id="",
            tool_name="wiki_read",
            ok=True,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "wiki_read", "ok": True, "mode": "list_pages", "domain": domain, "count": len(pages)},
        )
    page = wiki.read_page(ctx.actor, domain=domain, slug=slug)
    if page is None:
        err = f"Wiki page '{domain}/{slug}' not found."
        return ToolExecutionResult(
            call_id="",
            tool_name="wiki_read",
            ok=False,
            error=err,
            model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
            ui_view={"tool": "wiki_read", "ok": False, "error": err},
        )
    payload = {
        "ok": True,
        "mode": "page",
        "domain": page.domain,
        "slug": page.slug,
        "title": page.title,
        "summary": page.summary,
        "tags": page.tags,
        "sources": page.sources,
        "version": page.version,
        "updated_at": page.updated_at,
        "content": page.content,
    }
    return ToolExecutionResult(
        call_id="",
        tool_name="wiki_read",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "wiki_read", "ok": True, "page": page.page_key, "version": page.version},
        source_refs=[{"kind": "wiki_page", "page": page.page_key, "version": str(page.version)}],
    )


def _handle_wiki_write(wiki: WikiMemoryService, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    try:
        page = wiki.write_page(
            ctx.actor,
            domain=str(args.get("domain", "")),
            slug=str(args.get("slug", "")),
            title=str(args.get("title", "")),
            summary=str(args.get("summary", "")),
            content=str(args.get("content", "")),
            tags=[str(t) for t in (args.get("tags") or [])],
            source=f"turn:{ctx.turn_id}",
            mode="append" if args.get("mode") == "append" else "upsert",
        )
    except ValueError as exc:
        err = str(exc)
        return ToolExecutionResult(
            call_id="",
            tool_name="wiki_write",
            ok=False,
            error=err,
            model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
            ui_view={"tool": "wiki_write", "ok": False, "error": err},
        )
    payload = {
        "ok": True,
        "page": page.page_key,
        "title": page.title,
        "version": page.version,
        "sha256": page.sha256,
    }
    return ToolExecutionResult(
        call_id="",
        tool_name="wiki_write",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "wiki_write", "ok": True, "page": page.page_key, "version": page.version},
    )


async def _handle_view_image(
    attachments: ImageAttachmentStore,
    documents: DocumentService,
    vision_model: ModelProvider | None,
    ctx: ToolContext,
    args: dict[str, Any],
) -> ToolExecutionResult:
    attachment_id = str(args.get("attachment_id", "")).strip()
    ref = attachments.get_ref(ctx.actor, attachment_id)
    if ref is None:
        err = f"Image attachment {attachment_id!r} not found or access denied."
        return ToolExecutionResult(
            call_id="",
            tool_name="view_image",
            ok=False,
            error=err,
            model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
            ui_view={"tool": "view_image", "ok": False, "error": err},
        )

    if vision_model is not None:
        question = str(args.get("question", "")).strip()
        prompt = (
            question
            if question
            else "Extract all visible text verbatim and provide a concise, structured description of this image."
        )
        res = await describe_image_with_vision_model(
            actor=ctx.actor,
            attachment_id=attachment_id,
            attachments=attachments,
            documents=documents,
            vision_model=vision_model,
            prompt=prompt,
        )
        ok = bool(res.get("ok"))
        return ToolExecutionResult(
            call_id="",
            tool_name="view_image",
            ok=ok,
            error=str(res.get("error")) if not ok else None,
            model_view=json.dumps(res, ensure_ascii=False),
            ui_view={"tool": "view_image", "ok": ok, "attachment_id": attachment_id, "file_id": res.get("file_id")},
        )

    # Codex/DSH explicit capability refusal when no vision route is available.
    err = (
        f"Image {attachment_id!r} ({ref.filename}, {ref.width}x{ref.height} {ref.media_type}) cannot be analyzed "
        "because no vision-capable model or AGENT_VISION_MODEL auxiliary slot is configured."
    )
    payload = {
        "ok": False,
        "error": err,
        "attachment_id": ref.attachment_id,
        "filename": ref.filename,
        "media_type": ref.media_type,
        "width": ref.width,
        "height": ref.height,
    }
    return ToolExecutionResult(
        call_id="",
        tool_name="view_image",
        ok=False,
        error=err,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "view_image", "ok": False, "attachment_id": attachment_id},
    )


def _handle_emit_card(ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    del ctx
    try:
        card = UICardBlock.model_validate(
            {
                "card_type": str(args.get("card_type", "")).strip(),
                "title": str(args.get("title", "")).strip(),
                "summary": str(args.get("summary", "")).strip(),
                "data": args.get("data") if isinstance(args.get("data"), dict) else {},
                "actions": args.get("actions") if isinstance(args.get("actions"), list) else [],
            }
        )
    except Exception as exc:
        err = f"Invalid UI card payload: {exc}"
        return ToolExecutionResult(
            call_id="",
            tool_name="emit_card",
            ok=False,
            error=err,
            model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
            ui_view={"tool": "emit_card", "ok": False, "error": err},
        )
    card_dict = card.model_dump(mode="json")
    return ToolExecutionResult(
        call_id="",
        tool_name="emit_card",
        ok=True,
        model_view=json.dumps({"ok": True, "emitted": True, "card_type": card.card_type, "title": card.title}, ensure_ascii=False),
        ui_view={"tool": "emit_card", "ok": True, "ui_card": card_dict},
    )


def _handle_schedule_task(schedules: ScheduleStore, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    action = str(args.get("action", "")).strip().lower()
    try:
        if action == "list":
            jobs = schedules.list_jobs(ctx.actor)
            payload: dict[str, Any] = {
                "ok": True,
                "action": "list",
                "jobs": [
                    {
                        "job_id": j.job_id,
                        "name": j.name,
                        "schedule_kind": j.schedule_kind,
                        "schedule_expr": j.schedule_expr,
                        "timezone": j.timezone,
                        "enabled": j.enabled,
                        "next_run_at": j.next_run_at.isoformat() if j.next_run_at else None,
                        "last_status": j.last_status,
                        "run_count": j.run_count,
                    }
                    for j in jobs
                ],
            }
        elif action == "create":
            job = schedules.create_job(
                ctx.actor,
                name=str(args.get("name", "")).strip() or "Scheduled Task",
                schedule_kind=str(args.get("schedule_kind", "interval")).strip(),  # type: ignore[arg-type]
                schedule_expr=str(args.get("schedule_expr", "")).strip(),
                prompt=str(args.get("prompt", "")).strip(),
                timezone_name=str(args.get("timezone", "UTC")).strip() or "UTC",
                thread_id=ctx.thread_id,
            )
            payload = {
                "ok": True,
                "action": "create",
                "job_id": job.job_id,
                "name": job.name,
                "schedule_kind": job.schedule_kind,
                "schedule_expr": job.schedule_expr,
                "timezone": job.timezone,
                "next_run_at": job.next_run_at.isoformat() if job.next_run_at else None,
            }
        elif action in {"pause", "resume"}:
            job_id = str(args.get("job_id", "")).strip()
            updated = schedules.set_enabled(ctx.actor, job_id, enabled=(action == "resume"))
            if updated is None:
                raise ValueError(f"Scheduled job {job_id!r} not found.")
            payload = {"ok": True, "action": action, "job_id": updated.job_id, "enabled": updated.enabled}
        elif action == "delete":
            job_id = str(args.get("job_id", "")).strip()
            deleted = schedules.delete_job(ctx.actor, job_id)
            if not deleted:
                raise ValueError(f"Scheduled job {job_id!r} not found.")
            payload = {"ok": True, "action": "delete", "job_id": job_id}
        else:
            raise ValueError(f"Unsupported schedule_task action {action!r}.")
    except ValueError as exc:
        err = str(exc)
        return ToolExecutionResult(
            call_id="",
            tool_name="schedule_task",
            ok=False,
            error=err,
            model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
            ui_view={"tool": "schedule_task", "ok": False, "action": action, "error": err},
        )

    return ToolExecutionResult(
        call_id="",
        tool_name="schedule_task",
        ok=True,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={"tool": "schedule_task", "ok": True, "action": action, "job_id": payload.get("job_id")},
    )
