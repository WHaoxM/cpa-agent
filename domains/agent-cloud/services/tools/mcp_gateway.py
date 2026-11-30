"""Production MCP client gateway adapted from DeepSeek Harness dsh-mcp-client & Codex mcp_connection_manager.

Features:
- Standard `mcp__<serverName>__<rawName>` double-underscore tool naming (Claude Code / Codex / DSH convention)
- Both `stdio` and `streamable-http` transports via official `mcp` Python SDK (1.x & 2.x compatible)
- Startup timeout, per-call timeout, and bounded close timeout
- `tool_loading="eager"` or `"on-demand"` (keeps bulky server schemas out of prompt until `mcp__<server>__load_tools`)
- MCP Resources discovery & reading (`mcp__<server>__list_resources`, `mcp__<server>__read_resource`)
- Declarative YAML/JSON config loader with `${ENV_VAR}` expansion & secret redaction in diagnostics
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from contracts import ToolExecutionResult, ToolRiskLevel, ToolSpec

from .registry import ToolContext, ToolRegistry

_SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_ENV_TEMPLATE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


@dataclass(slots=True)
class MCPServerConfig:
    """Declarative MCP server configuration supporting stdio & streamable-http transports."""

    name: str
    transport: Literal["stdio", "streamable-http"] = "stdio"
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] | None = None
    url: str = ""
    headers: dict[str, str] | None = None
    risk_level: ToolRiskLevel = ToolRiskLevel.EXTERNAL
    tool_loading: Literal["eager", "on-demand"] = "eager"
    expose_resources: bool = True
    startup_timeout_seconds: float = 20.0
    tool_call_timeout_seconds: float = 60.0
    close_timeout_seconds: float = 5.0
    fail_on_startup_error: bool = True
    tool_prefix: str | None = None

    def validate(self) -> None:
        if not _SERVER_NAME_RE.match(self.name):
            raise ValueError(f"Invalid MCP server name {self.name!r}; must match {_SERVER_NAME_RE.pattern}")
        if self.transport == "stdio" and not self.command:
            raise ValueError(f"MCP stdio server {self.name!r} requires a non-empty command.")
        if self.transport == "streamable-http" and not self.url:
            raise ValueError(f"MCP streamable-http server {self.name!r} requires a non-empty url.")


def _expand_env(value: str) -> str:
    return _ENV_TEMPLATE_RE.sub(lambda m: os.getenv(m.group(1), ""), value)


def load_mcp_configs_from_file(path: str | Path) -> list[MCPServerConfig]:
    """Load declarative MCP server definitions from YAML or JSON with `${ENV_VAR}` expansion."""
    p = Path(path)
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    entries = raw.get("servers", raw) if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        raise ValueError(f"MCP config {p} must contain a list or a 'servers' list.")

    configs: list[MCPServerConfig] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        env_map = {k: _expand_env(str(v)) for k, v in (item.get("env") or {}).items()} if item.get("env") else None
        headers = {k: _expand_env(str(v)) for k, v in (item.get("headers") or {}).items()} if item.get("headers") else None
        cfg = MCPServerConfig(
            name=str(item["name"]),
            transport=item.get("transport", "stdio"),
            command=_expand_env(str(item.get("command", ""))),
            args=[_expand_env(str(a)) for a in (item.get("args") or [])],
            env=env_map,
            url=_expand_env(str(item.get("url", ""))),
            headers=headers,
            risk_level=ToolRiskLevel(item.get("risk_level", ToolRiskLevel.EXTERNAL.value)),
            tool_loading=item.get("tool_loading", "eager"),
            expose_resources=bool(item.get("expose_resources", True)),
            startup_timeout_seconds=float(item.get("startup_timeout_seconds", 20.0)),
            tool_call_timeout_seconds=float(item.get("tool_call_timeout_seconds", 60.0)),
            close_timeout_seconds=float(item.get("close_timeout_seconds", 5.0)),
            fail_on_startup_error=bool(item.get("fail_on_startup_error", True)),
            tool_prefix=item.get("tool_prefix"),
        )
        cfg.validate()
        configs.append(cfg)
    return configs


class MCPGateway:
    """Manages live MCP ClientSession connections, eager/on-demand tools, and MCP resources."""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry
        self._owner_tasks: dict[str, asyncio.Task[None]] = {}
        self._stop_events: dict[str, asyncio.Event] = {}
        self._configs: dict[str, MCPServerConfig] = {}
        self._sessions: dict[str, ClientSession] = {}
        self._registered_tools: dict[str, list[str]] = {}
        self._deferred_catalog: dict[str, list[tuple[ToolSpec, Any]]] = {}

    def list_servers(self) -> list[dict[str, Any]]:
        """Return live status of all mounted MCP servers (secrets redacted)."""
        out: list[dict[str, Any]] = []
        for name, cfg in self._configs.items():
            out.append(
                {
                    "name": name,
                    "transport": cfg.transport,
                    "tool_loading": cfg.tool_loading,
                    "risk_level": cfg.risk_level.value,
                    "connected": name in self._sessions,
                    "active_tools": list(self._registered_tools.get(name, [])),
                    "deferred_tools": [s.name for s, _ in self._deferred_catalog.get(name, [])],
                    "expose_resources": cfg.expose_resources,
                }
            )
        return out

    async def mount_server(self, config: MCPServerConfig) -> list[ToolSpec]:
        """Connect to a stdio or streamable-http MCP server, discover tools/resources, and register them."""
        config.validate()
        if config.name in self._sessions:
            raise ValueError(f"Duplicate MCP server name {config.name!r} already mounted.")
        try:
            return await self._mount_inner(config)
        except Exception:
            await self.unmount_server(config.name)
            if config.fail_on_startup_error:
                raise
            return []

    async def mount_stdio_server(self, config: MCPServerConfig) -> list[ToolSpec]:
        """Convenience alias for mounting a stdio MCP server."""
        config.transport = "stdio"
        return await self.mount_server(config)

    async def _run_server_owner(
        self,
        config: MCPServerConfig,
        ready: asyncio.Future[ClientSession],
        stop_event: asyncio.Event,
    ) -> None:
        """Dedicated owner task keeping anyio cancel scopes inside one task from connect to teardown."""
        try:
            async with AsyncExitStack() as stack:
                if config.transport == "stdio":
                    params = StdioServerParameters(command=config.command, args=config.args, env=config.env)
                    read_stream, write_stream = await stack.enter_async_context(stdio_client(params))
                else:
                    from mcp.client import streamable_http as sh_mod

                    if hasattr(sh_mod, "streamable_http_client"):
                        http_client = await stack.enter_async_context(
                            sh_mod.create_mcp_http_client(headers=config.headers or None)
                        )
                        streams = await stack.enter_async_context(
                            sh_mod.streamable_http_client(config.url, http_client=http_client)
                        )
                    else:
                        streams = await stack.enter_async_context(
                            sh_mod.streamablehttp_client(config.url, headers=config.headers or {})
                        )
                    read_stream, write_stream = streams[0], streams[1]

                session = await stack.enter_async_context(ClientSession(read_stream, write_stream))
                await session.initialize()
                if not ready.done():
                    ready.set_result(session)
                await stop_event.wait()
        except BaseException as exc:
            if not ready.done():
                ready.set_exception(exc)

    async def _mount_inner(self, config: MCPServerConfig) -> list[ToolSpec]:
        loop = asyncio.get_running_loop()
        ready: asyncio.Future[ClientSession] = loop.create_future()
        stop_event = asyncio.Event()
        owner_task = asyncio.create_task(
            self._run_server_owner(config, ready, stop_event),
            name=f"mcp-owner-{config.name}",
        )
        self._owner_tasks[config.name] = owner_task
        self._stop_events[config.name] = stop_event
        self._configs[config.name] = config

        session = await asyncio.wait_for(asyncio.shield(ready), timeout=config.startup_timeout_seconds)
        self._sessions[config.name] = session

        tools_resp = await asyncio.wait_for(session.list_tools(), timeout=config.startup_timeout_seconds)
        prefix = config.tool_prefix if config.tool_prefix is not None else f"mcp__{config.name}__"
        seen_remote: set[str] = set()
        discovered: list[tuple[ToolSpec, Any]] = []

        for remote in tools_resp.tools:
            if remote.name in seen_remote:
                raise ValueError(f"MCP server {config.name!r} advertised duplicate tool name {remote.name!r}.")
            seen_remote.add(remote.name)
            public_name = f"{prefix}{remote.name}"
            raw_schema = getattr(remote, "input_schema", None) or getattr(remote, "inputSchema", None)
            schema = raw_schema if isinstance(raw_schema, dict) else {"type": "object", "properties": {}}
            spec = ToolSpec(
                name=public_name,
                description=remote.description or f"MCP tool {remote.name} from {config.name}",
                input_schema=schema,
                risk_level=config.risk_level,
                source="mcp",
                server_name=config.name,
                timeout_seconds=config.tool_call_timeout_seconds,
            )
            handler = self._make_tool_handler(
                session=session,
                server_name=config.name,
                remote_name=remote.name,
                public_name=public_name,
            )
            discovered.append((spec, handler))

        registered_names: list[str] = []
        active_specs: list[ToolSpec] = []

        if config.tool_loading == "on-demand":
            self._deferred_catalog[config.name] = discovered
            catalog_preview = ", ".join(f"{s.name}: {s.description[:80]}" for s, _ in discovered)
            loader_name = f"{prefix}load_tools"
            loader_spec = ToolSpec(
                name=loader_name,
                description=(
                    f"Load on-demand tools from MCP server '{config.name}' into active tool list. "
                    f"Available: {catalog_preview[:500]}"
                ),
                input_schema={
                    "type": "object",
                    "properties": {
                        "tool_names": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Optional subset of tool names to load; omit to load all.",
                        }
                    },
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="mcp",
                server_name=config.name,
            )
            self._registry.register(loader_spec, self._make_loader_handler(config.name))
            registered_names.append(loader_name)
            active_specs.append(loader_spec)
        else:
            for spec, handler in discovered:
                self._registry.register(spec, handler)
                registered_names.append(spec.name)
                active_specs.append(spec)

        if config.expose_resources:
            list_res_spec = ToolSpec(
                name=f"{prefix}list_resources",
                description=f"List available MCP resources exposed by server '{config.name}'.",
                input_schema={"type": "object", "properties": {}},
                risk_level=ToolRiskLevel.READ_ONLY,
                source="mcp",
                server_name=config.name,
                timeout_seconds=config.tool_call_timeout_seconds,
            )
            read_res_spec = ToolSpec(
                name=f"{prefix}read_resource",
                description=f"Read a specific MCP resource URI from server '{config.name}'.",
                input_schema={
                    "type": "object",
                    "properties": {"uri": {"type": "string", "minLength": 1}},
                    "required": ["uri"],
                },
                risk_level=ToolRiskLevel.READ_ONLY,
                source="mcp",
                server_name=config.name,
                timeout_seconds=config.tool_call_timeout_seconds,
            )
            self._registry.register(list_res_spec, self._make_list_resources_handler(session, config.name, list_res_spec.name))
            self._registry.register(read_res_spec, self._make_read_resource_handler(session, config.name, read_res_spec.name))
            registered_names.extend([list_res_spec.name, read_res_spec.name])
            active_specs.extend([list_res_spec, read_res_spec])

        self._registered_tools[config.name] = registered_names
        return active_specs

    def _make_loader_handler(self, server_name: str):
        async def _load(ctx: ToolContext, arguments: dict[str, Any]) -> ToolExecutionResult:
            del ctx
            entries = self._deferred_catalog.get(server_name, [])
            requested = set(arguments.get("tool_names") or [])
            loaded_names: list[str] = []
            for spec, handler in entries:
                if not requested or spec.name in requested or spec.name.split("__")[-1] in requested:
                    self._registry.register(spec, handler)
                    if spec.name not in self._registered_tools.setdefault(server_name, []):
                        self._registered_tools[server_name].append(spec.name)
                    loaded_names.append(spec.name)
            payload = {"ok": True, "server": server_name, "loaded_tools": loaded_names}
            return ToolExecutionResult(
                call_id="",
                tool_name=f"mcp__{server_name}__load_tools",
                ok=True,
                model_view=json.dumps(payload, ensure_ascii=False),
                ui_view={"tool": f"mcp__{server_name}__load_tools", "ok": True, "loaded_tools": loaded_names},
            )

        return _load

    def _make_tool_handler(
        self,
        *,
        session: ClientSession,
        server_name: str,
        remote_name: str,
        public_name: str,
    ):
        async def _handler(ctx: ToolContext, arguments: dict[str, Any]) -> ToolExecutionResult:
            del ctx
            res = await session.call_tool(remote_name, arguments=arguments)
            is_error = bool(getattr(res, "is_error", getattr(res, "isError", False)))
            texts: list[str] = []
            for block in getattr(res, "content", []) or []:
                text = getattr(block, "text", None)
                texts.append(str(text) if text is not None else str(block))
            joined = "\n".join(texts).strip()
            payload = {"ok": not is_error, "server": server_name, "remote_tool": remote_name, "content": joined}
            return ToolExecutionResult(
                call_id="",
                tool_name=public_name,
                ok=not is_error,
                error=joined if is_error else None,
                model_view=json.dumps(payload, ensure_ascii=False),
                ui_view={
                    "tool": public_name,
                    "source": "mcp",
                    "server": server_name,
                    "remote_tool": remote_name,
                    "ok": not is_error,
                    "preview": joined[:240],
                },
            )

        return _handler

    def _make_list_resources_handler(self, session: ClientSession, server_name: str, public_name: str):
        async def _handler(ctx: ToolContext, arguments: dict[str, Any]) -> ToolExecutionResult:
            del ctx, arguments
            resp = await session.list_resources()
            items = [
                {
                    "uri": str(getattr(r, "uri", "")),
                    "name": getattr(r, "name", ""),
                    "description": getattr(r, "description", None) or "",
                    "mime_type": getattr(r, "mime_type", getattr(r, "mimeType", None)) or "",
                }
                for r in (getattr(resp, "resources", []) or [])
            ]
            payload = {"ok": True, "server": server_name, "resources": items}
            return ToolExecutionResult(
                call_id="",
                tool_name=public_name,
                ok=True,
                model_view=json.dumps(payload, ensure_ascii=False),
                ui_view={"tool": public_name, "source": "mcp", "server": server_name, "count": len(items)},
            )

        return _handler

    def _make_read_resource_handler(self, session: ClientSession, server_name: str, public_name: str):
        async def _handler(ctx: ToolContext, arguments: dict[str, Any]) -> ToolExecutionResult:
            del ctx
            uri = str(arguments.get("uri", "")).strip()
            resp = await session.read_resource(uri)
            chunks: list[str] = []
            for item in getattr(resp, "contents", []) or []:
                text = getattr(item, "text", None)
                if text is not None:
                    chunks.append(str(text))
                else:
                    blob = getattr(item, "blob", None)
                    chunks.append(f"[binary blob: {len(str(blob))} chars]" if blob else str(item))
            joined = "\n".join(chunks)
            payload = {"ok": True, "server": server_name, "uri": uri, "content": joined}
            return ToolExecutionResult(
                call_id="",
                tool_name=public_name,
                ok=True,
                model_view=json.dumps(payload, ensure_ascii=False),
                ui_view={"tool": public_name, "source": "mcp", "server": server_name, "uri": uri, "chars": len(joined)},
                source_refs=[{"kind": "mcp_resource", "server": server_name, "uri": uri}],
            )

        return _handler

    async def unmount_server(self, name: str) -> bool:
        """Unregister tools and cleanly close a single mounted MCP server inside its owner task."""
        existed = name in self._configs or name in self._owner_tasks or name in self._sessions
        for tool_name in self._registered_tools.pop(name, []):
            self._registry.unregister(tool_name)
        self._deferred_catalog.pop(name, None)
        self._sessions.pop(name, None)
        cfg = self._configs.pop(name, None)
        stop_event = self._stop_events.pop(name, None)
        owner_task = self._owner_tasks.pop(name, None)
        if stop_event is not None:
            stop_event.set()
        if owner_task is not None:
            timeout = cfg.close_timeout_seconds if cfg else 5.0
            try:
                await asyncio.wait_for(owner_task, timeout=timeout)
            except TimeoutError:
                owner_task.cancel()
                try:
                    await owner_task
                except BaseException:
                    pass
            except BaseException:
                pass
        return existed

    async def close(self) -> None:
        for name in list(self._owner_tasks.keys()):
            await self.unmount_server(name)
