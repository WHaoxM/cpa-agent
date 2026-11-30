"""Unified MCP-compatible ToolRegistry with per-tool timeout policy and Codex/DSH head+tail spill."""

from __future__ import annotations

import asyncio
import inspect
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from contracts import ActorScope, ToolExecutionResult, ToolSpec
from services.files import DocumentService, spill_or_keep, truncate_head_tail


@dataclass(slots=True)
class ToolContext:
    """Server-authoritative execution context passed to every tool handler."""

    actor: ActorScope
    thread_id: str
    turn_id: str
    subagent_depth: int = 0
    max_subagent_depth: int = 1
    metadata: dict[str, Any] = field(default_factory=dict)


ToolHandler = Callable[[ToolContext, dict[str, Any]], Awaitable[ToolExecutionResult] | ToolExecutionResult]


class ToolRegistry:
    """Registers builtin, plugin, app, and external MCP tools under one contract."""

    def __init__(
        self,
        *,
        documents: DocumentService | None = None,
        max_model_view_tokens: int = 2500,
        max_model_view_bytes: int = 12_000,
    ) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, ToolHandler] = {}
        self._documents = documents
        self._max_tokens = max_model_view_tokens
        self._max_bytes = max_model_view_bytes

    def register(self, spec: ToolSpec, handler: ToolHandler) -> None:
        self._specs[spec.name] = spec
        self._handlers[spec.name] = handler

    def unregister(self, name: str) -> None:
        self._specs.pop(name, None)
        self._handlers.pop(name, None)

    def get_spec(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def list_specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    async def execute(
        self,
        *,
        call_id: str,
        tool_name: str,
        ctx: ToolContext,
        arguments: dict[str, Any],
    ) -> ToolExecutionResult:
        spec = self._specs.get(tool_name)
        handler = self._handlers.get(tool_name)
        if spec is None or handler is None:
            return ToolExecutionResult(
                call_id=call_id,
                tool_name=tool_name,
                ok=False,
                error=f"Unknown tool {tool_name!r}.",
                model_view=json.dumps({"ok": False, "error": f"Unknown tool {tool_name!r}."}, ensure_ascii=False),
                ui_view={"tool": tool_name, "ok": False, "error": f"Unknown tool {tool_name!r}."},
            )

        started = time.perf_counter()
        try:
            raw = handler(ctx, arguments)
            if inspect.isawaitable(raw):
                result = await asyncio.wait_for(raw, timeout=spec.timeout_seconds)
            else:
                result = raw
        except TimeoutError:
            elapsed = int((time.perf_counter() - started) * 1000)
            msg = f"Tool {tool_name!r} timed out after {spec.timeout_seconds:g}s."
            return ToolExecutionResult(
                call_id=call_id,
                tool_name=tool_name,
                ok=False,
                error=msg,
                model_view=json.dumps({"ok": False, "timed_out": True, "error": msg}, ensure_ascii=False),
                ui_view={"tool": tool_name, "ok": False, "timed_out": True, "error": msg},
                duration_ms=elapsed,
            )
        except Exception as exc:
            elapsed = int((time.perf_counter() - started) * 1000)
            msg = f"{type(exc).__name__}: {exc}"
            return ToolExecutionResult(
                call_id=call_id,
                tool_name=tool_name,
                ok=False,
                error=msg,
                model_view=json.dumps({"ok": False, "error": msg}, ensure_ascii=False),
                ui_view={"tool": tool_name, "ok": False, "error": msg},
                duration_ms=elapsed,
            )

        elapsed = int((time.perf_counter() - started) * 1000)
        result.call_id = call_id
        result.tool_name = tool_name
        result.duration_ms = elapsed

        # Codex head+tail dual-budget truncation + DeepSeek-Harness spill-to-storage.
        # Avoid re-spilling read_document itself (it already paginates explicitly).
        if self._documents is not None and tool_name != "read_document":
            spilled = spill_or_keep(
                documents=self._documents,
                actor=ctx.actor,
                tool_name=tool_name,
                call_id=call_id or "call",
                text=result.model_view,
                max_tokens=self._max_tokens,
                max_bytes=self._max_bytes,
            )
            if spilled.truncated:
                result.model_view = spilled.text
                result.truncated = True
                result.spilled_file_id = spilled.spilled_file_id
                result.ui_view = {
                    **result.ui_view,
                    "truncated": True,
                    "spilled_file_id": spilled.spilled_file_id,
                    "original_chars": spilled.original_chars,
                }
        else:
            preview, did_truncate = truncate_head_tail(
                result.model_view,
                max_tokens=self._max_tokens,
                max_bytes=self._max_bytes,
                pointer_note="use smaller max_chars or paginate with offset",
            )
            if did_truncate:
                result.model_view = preview
                result.truncated = True
                result.ui_view = {**result.ui_view, "truncated": True}

        return result
