"""Interactive terminal CLI for agent-cloud with live streaming, /compact, /todos, /plugins, and [y/s/N] approval."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
from typing import Any

from runtime import AgentCloudRuntime
from contracts import (
    ActorScope,
    ApprovalResolution,
    EventType,
    ExplicitContext,
    ItemType,
    PermissionMode,
    TurnRequest,
    UserInputResponse,
)


async def _run_interactive_cli(
    *,
    data_dir: str | None,
    user_id: str,
    tenant_id: str,
    mode: PermissionMode,
    workspace: str | None,
    mcp_config: str | None,
) -> None:
    runtime = AgentCloudRuntime.create(
        data_dir=data_dir,
        workspace_root=workspace,
        mcp_config_path=mcp_config,
        use_llm_compaction=True,
    )
    await runtime.start()
    actor = ActorScope(tenant_id=tenant_id, user_id=user_id)
    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id, permission_mode=mode)
    attached_files: list[str] = []
    attached_images: list[str] = []

    print(
        f"agent-cloud CLI ready | model={runtime.model.default_model} | vision={runtime.model.supports_image_input or (runtime.vision_model is not None)} "
        f"| thread={thread.thread_id} | mode={mode.value} | plugins={len(runtime.plugins.list_plugins())} | mcp={len(runtime.mcp_gateway.list_servers())}"
    )
    print(
        "Commands: /mode <readonly|default|auto> | /attach <file|image> | /memory | /wiki [domain|search <q>] | /reflect | "
        "/recall <q> | /mcp [add <name> <url|cmd> [args...]|remove <name>] | /compact | /todos | /plugins | /tools | /skills | /new | /quit\n"
    )

    try:
        while True:
            try:
                raw = (await asyncio.to_thread(input, "you> ")).strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not raw:
                continue
            if raw == "/quit":
                break
            if raw == "/new":
                thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id, permission_mode=mode)
                attached_files.clear()
                attached_images.clear()
                print(f"[new thread: {thread.thread_id} (fresh memory + wiki index snapshot will load on next turn)]")
                continue
            if raw == "/memory":
                if runtime.reflector and runtime.reflector.has_pending:
                    print("[waiting for background memory reflection to finish...]")
                    await runtime.reflector.drain(timeout_seconds=15.0)
                print(f"[SQLite DB: {runtime.memory.db_path}]")
                print(runtime.context_builder.build_frozen_memory_block(actor))
                continue
            if raw == "/wiki" or raw.startswith("/wiki "):
                if runtime.reflector and runtime.reflector.has_pending:
                    print("[waiting for background memory reflection to finish...]")
                    await runtime.reflector.drain(timeout_seconds=15.0)
                arg = raw[len("/wiki") :].strip()
                if not arg:
                    print(f"[Wiki Vault: {runtime.wiki.wiki_dir(actor)}]")
                    print(runtime.wiki.read_index_markdown(actor))
                    if not runtime.wiki.list_pages(actor) and runtime.reflector:
                        recent = runtime.reflector.recent_reports(actor, limit=3)
                        if recent:
                            print(f"[recent reflections: {recent}]")
                elif arg.startswith("search "):
                    q = arg[len("search ") :].strip()
                    hits = runtime.wiki.search(actor, query=q, limit=8)
                    if not hits:
                        print("  (no wiki pages matched)")
                    for h in hits:
                        print(f"  - [[{h['page_key']}]] {h['title']} (v{h['version']}): {h['summary']}")
                else:
                    pages = runtime.wiki.list_pages(actor, domain=arg)
                    if not pages:
                        print(f"  (no pages in domain '{arg}')")
                    for p in pages:
                        print(f"  - [[{p.page_key}]] {p.title} (v{p.version}): {p.summary}")
                continue
            if raw == "/reflect":
                turns = runtime.store.list_turns(actor, thread.thread_id)
                if not turns or runtime.reflector is None:
                    print("[nothing to reflect on yet]")
                    continue
                last = turns[-1]
                rep = await runtime.reflector.reflect_now(
                    actor=actor,
                    thread_id=last.thread_id,
                    turn_id=last.turn_id,
                    user_message=last.user_message,
                    reply=last.reply,
                )
                print(
                    f"[reflection {rep.status}: user_ops={rep.user_ops}, memory_ops={rep.memory_ops}, "
                    f"wiki={rep.wiki_pages_updated}, errors={rep.errors}]"
                )
                continue
            if raw == "/schedules":
                jobs = runtime.schedules.list_jobs(actor)
                if not jobs:
                    print("  (no scheduled tasks or heartbeats)")
                for j in jobs:
                    print(
                        f"  - {j.job_id} [{j.schedule_kind}:{j.schedule_expr} {j.timezone}] "
                        f"enabled={j.enabled} next={j.next_run_at} runs={j.run_count} ({j.name})"
                    )
                continue
            if raw == "/inbox":
                items = runtime.schedules.list_inbox(actor, limit=10)
                if not items:
                    print("  (proactive inbox is empty)")
                for it in items:
                    mark = " " if it.read else "*"
                    print(f"  {mark} [{it.item_id}] {it.title}: {it.content[:140]}")
                continue
            if raw.startswith("/recall "):
                q = raw.split(None, 1)[1].strip()
                hits = runtime.store.search_turns_fts(actor, query=q, limit=6)
                if not hits:
                    print("  (no past sessions matched)")
                for h in hits:
                    print(f"  - [{h['thread_id']}] {h['thread_title']}: U={h['user_message'][:80]} | A={h['reply'][:80]}")
                continue
            if raw == "/mcp":
                srvs = runtime.mcp_gateway.list_servers()
                if not srvs:
                    print("  (no MCP servers mounted; use `/mcp add <name> <url|cmd> [args...]` or `--mcp-config mcp.public.yaml`)")
                for s in srvs:
                    print(f"  - {s['name']} [{s['transport']}/{s['tool_loading']}] active={s['active_tools']} deferred={s['deferred_tools']}")
                continue
            if raw.startswith("/mcp add "):
                import shlex
                from contracts import ToolRiskLevel
                from services.tools import MCPServerConfig

                parts = shlex.split(raw[len("/mcp add ") :])
                if len(parts) < 2:
                    print("Usage: /mcp add <name> <https://...|command> [args...]")
                    continue
                target = parts[1]
                if target.startswith(("http://", "https://")):
                    cfg = MCPServerConfig(
                        name=parts[0],
                        transport="streamable-http",
                        url=target,
                        risk_level=ToolRiskLevel.READ_ONLY,
                        expose_resources=False,
                    )
                else:
                    cfg = MCPServerConfig(name=parts[0], transport="stdio", command=target, args=parts[2:])
                try:
                    specs = await runtime.mcp_gateway.mount_server(cfg)
                    print(f"[mounted MCP '{cfg.name}' ({cfg.transport}) -> {[s.name for s in specs]}]")
                except Exception as exc:
                    print(f"[failed to mount MCP '{cfg.name}': {exc}]")
                continue
            if raw.startswith("/mcp remove "):
                name = raw[len("/mcp remove ") :].strip()
                ok = await runtime.mcp_gateway.unmount_server(name)
                print(f"[unmounted '{name}': {ok}]")
                continue
            if raw == "/tools":
                for t in runtime.tools.list_specs():
                    print(f"  - {t.name} [{t.source}/{t.risk_level.value}]: {t.description[:80]}")
                continue
            if raw == "/skills":
                for s in runtime.skills.list_catalog():
                    print(f"  - {s['name']} ({s['sha256']}): {s['description']}")
                continue
            if raw == "/plugins":
                for p in runtime.plugins.list_plugins():
                    print(f"  - {p}")
                continue
            if raw == "/todos":
                todos = runtime.store.get_todos(actor, thread.thread_id)
                if not todos:
                    print("  (no todos)")
                for t in todos:
                    print(f"  - [{t.status}] ({t.id}, {t.priority}) {t.content}")
                continue
            if raw == "/compact":
                rec = await runtime.harness.compact_thread_now(actor, thread.thread_id)
                if rec is None:
                    print("[nothing to compact yet]")
                else:
                    print(f"[compacted {rec.compacted_message_count} turns -> {rec.compaction_id}]")
                continue
            if raw.startswith("/mode "):
                val = raw.split(None, 1)[1].strip()
                mode = PermissionMode(val)
                runtime.store.update_thread_permission_mode(actor, thread.thread_id, mode)
                print(f"[permission_mode -> {mode.value}]")
                continue
            if raw.startswith("/attach "):
                from services.files import is_image_file

                fpath = Path(raw.split(None, 1)[1].strip())
                if not fpath.exists():
                    print(f"[file not found: {fpath}]")
                    continue
                raw_bytes = fpath.read_bytes()
                if is_image_file(fpath.name):
                    try:
                        ref = runtime.attachments.ingest_image(actor, filename=fpath.name, data=raw_bytes)
                    except ValueError as exc:
                        print(f"[image attach failed: {exc}]")
                        continue
                    attached_images.append(ref.attachment_id)
                    print(f"[attached image {ref.filename} -> {ref.attachment_id} ({ref.width}x{ref.height} {ref.media_type})]")
                else:
                    doc = runtime.documents.ingest_file(actor, filename=fpath.name, data=raw_bytes)
                    attached_files.append(doc.file_id)
                    warn = f", warnings={doc.warnings}" if doc.warnings else ""
                    print(
                        f"[attached document {doc.filename} -> {doc.file_id} "
                        f"({doc.char_count} chars, parse={doc.parse_status}, pages={doc.page_count}{warn})]"
                    )
                continue

            req = TurnRequest(
                actor=actor,
                thread_id=thread.thread_id,
                app_id=thread.app_id,
                explicit_context=ExplicitContext(
                    message=raw,
                    file_ids=list(attached_files),
                    image_ids=list(attached_images),
                ),
                permission_mode=mode,
            )
            attached_files.clear()
            attached_images.clear()

            pending_pause: tuple[str, Any] | None = None
            async for ev in runtime.harness.run_turn_stream(req):
                pause = _render_event(ev)
                if pause is not None:
                    pending_pause = pause

            while pending_pause is not None:
                kind, payload = pending_pause
                next_pause: tuple[str, Any] | None = None
                if kind == "approval":
                    ans = (await asyncio.to_thread(input, "approve tool? [y=once / s=session / N=reject]> ")).strip().lower()
                    approved = ans in {"y", "yes", "s", "session"}
                    scope = "session" if ans in {"s", "session"} else "once"
                    async for ev in runtime.harness.resolve_approval_stream(
                        actor=actor,
                        resolution=ApprovalResolution(approval_id=str(payload), approved=approved, scope=scope),
                    ):
                        p = _render_event(ev)
                        if p is not None:
                            next_pause = p
                elif kind == "input":
                    answers: dict[str, list[str]] = {}
                    for q in payload.get("questions") or []:
                        hdr = f"[{q.get('header')}] " if q.get("header") else ""
                        print(f"\n{hdr}{q['question']}")
                        opts = q.get("options") or []
                        for idx, opt in enumerate(opts, start=1):
                            desc = f" — {opt['description']}" if opt.get("description") else ""
                            print(f"  {idx}. {opt['label']}{desc}")
                        raw_ans = (await asyncio.to_thread(input, "answer (number or text)> ")).strip()
                        if raw_ans.isdigit() and 1 <= int(raw_ans) <= len(opts):
                            answers[q["id"]] = [opts[int(raw_ans) - 1]["label"]]
                        else:
                            answers[q["id"]] = [raw_ans] if raw_ans else []
                    async for ev in runtime.harness.resolve_user_input_stream(
                        actor=actor,
                        response=UserInputResponse(input_id=str(payload["input_id"]), answers=answers),
                    ):
                        p = _render_event(ev)
                        if p is not None:
                            next_pause = p
                pending_pause = next_pause
    finally:
        await runtime.close()


def _render_event(ev) -> tuple[str, Any] | None:
    if ev.event_type == EventType.ITEM_DELTA:
        if ev.item_type == ItemType.REASONING_SUMMARY and ev.delta:
            print(f"\033[2m{ev.delta}\033[0m", end="", flush=True)
        elif ev.item_type == ItemType.MESSAGE and ev.delta:
            print(ev.delta, end="", flush=True)
    elif ev.event_type == EventType.ITEM_COMPLETED:
        if ev.item_type == ItemType.MESSAGE:
            print()
        elif ev.item_type == ItemType.TOOL_CALL:
            spill = f" spill={ev.payload['spilled_file_id']}" if ev.payload.get("spilled_file_id") else ""
            print(f"\n[tool:{ev.payload.get('tool')} ok={ev.payload.get('ok')} {ev.payload.get('duration_ms', 0)}ms{spill}]")
        elif ev.item_type == ItemType.UI_CARD:
            print(f"\n[card:{ev.payload.get('card_type')}] {ev.payload.get('title')} — {ev.payload.get('summary', '')}")
        elif ev.item_type == ItemType.NOTICE:
            print(f"\n[notice: {ev.payload}]")
    elif ev.event_type == EventType.COMPACTION_APPLIED:
        print(f"\n[compaction:{ev.payload.get('mode')} compacted={ev.payload.get('compacted_turns')} turns]")
    elif ev.event_type == EventType.APPROVAL_REQUIRED:
        print(
            f"\n[approval required] tool={ev.payload.get('tool_name')} args={ev.payload.get('arguments')} "
            f"reason={ev.payload.get('reason')}"
        )
        return ("approval", str(ev.payload["approval_id"]))
    elif ev.event_type == EventType.INPUT_REQUIRED:
        return ("input", dict(ev.payload))
    elif ev.event_type == EventType.TURN_COMPLETED:
        usage = ev.payload.get("usage", {})
        print(
            f"[done status={ev.payload.get('status')} steps={ev.payload.get('steps')} "
            f"tokens={usage.get('total_tokens', 0)} cached={usage.get('cached_prompt_tokens', 0)}]\n"
        )
    elif ev.event_type == EventType.TURN_FAILED:
        print(f"\n[failed: {ev.payload.get('error')}]\n")
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive CLI for standalone agent-cloud.")
    parser.add_argument("--data-dir", default=None, help="Runtime data directory (default: $AGENT_CLOUD_HOME/data or ~/.agent-cloud/data).")
    parser.add_argument("--user-id", default="local-user")
    parser.add_argument("--tenant-id", default="default")
    parser.add_argument("--mode", default="default", choices=[m.value for m in PermissionMode])
    parser.add_argument("--workspace", default=None, help="Optional sandboxed workspace root directory (e.g. ~/.agent-cloud/workspace).")
    parser.add_argument("--mcp-config", default=None, help="Optional YAML/JSON MCP servers config file.")
    args = parser.parse_args()
    asyncio.run(
        _run_interactive_cli(
            data_dir=args.data_dir,
            user_id=args.user_id,
            tenant_id=args.tenant_id,
            mode=PermissionMode(args.mode),
            workspace=args.workspace,
            mcp_config=args.mcp_config,
        )
    )


if __name__ == "__main__":
    main()
