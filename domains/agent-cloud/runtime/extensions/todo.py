"""Structured Todo / Plan extension adapted from DeepSeek Harness `packages/todo/tool-todo`."""

from __future__ import annotations

import json
from typing import Any

from contracts import (
    HookRegistrar,
    StepHookContext,
    TodoItem,
    ToolExecutionResult,
    ToolRiskLevel,
    ToolSpec,
    WaterfallNext,
)
from services.storage import ThreadStore
from services.tools import ToolContext, ToolRegistry


class TodoPlugin:
    """Provides persistent per-thread `todo_write` / `todo_read` tools and injects active plan into context."""

    def __init__(self, *, store: ThreadStore, registry: ToolRegistry) -> None:
        self._store = store
        self._registry = registry

    @property
    def name(self) -> str:
        return "plugin.todo"

    def setup(self, host: HookRegistrar) -> None:
        self._registry.register(
            ToolSpec(
                name="todo_read",
                description="Read the current thread's structured task/todo checklist.",
                input_schema={"type": "object", "properties": {}},
                risk_level=ToolRiskLevel.READ_ONLY,
                source="plugin",
            ),
            self._handle_read,
        )
        self._registry.register(
            ToolSpec(
                name="todo_write",
                description="Replace the current thread's structured task checklist to track multi-step progress.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "todos": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "id": {"type": "string"},
                                    "content": {"type": "string"},
                                    "status": {
                                        "type": "string",
                                        "enum": ["pending", "in_progress", "completed", "cancelled"],
                                    },
                                    "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                                },
                                "required": ["id", "content", "status"],
                            },
                        }
                    },
                    "required": ["todos"],
                },
                risk_level=ToolRiskLevel.READ_ONLY,  # Safe internal scratchpad state, does not mutate external world
                source="plugin",
                parallel_safe=False,
            ),
            self._handle_write,
        )
        host.on_before_model(self._inject_active_todos)

    def _handle_read(self, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        del args
        items = self._store.get_todos(ctx.actor, ctx.thread_id)
        payload = {"ok": True, "todos": [t.model_dump() for t in items]}
        return ToolExecutionResult(
            call_id="",
            tool_name="todo_read",
            ok=True,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "todo_read", "ok": True, "count": len(items)},
        )

    def _handle_write(self, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        raw_items = args.get("todos") or []
        parsed = [TodoItem.model_validate(item) for item in raw_items]
        saved = self._store.save_todos(ctx.actor, ctx.thread_id, parsed)
        payload = {"ok": True, "count": len(saved), "todos": [t.model_dump() for t in saved]}
        return ToolExecutionResult(
            call_id="",
            tool_name="todo_write",
            ok=True,
            model_view=json.dumps(payload, ensure_ascii=False),
            ui_view={"tool": "todo_write", "ok": True, "todos": [t.model_dump() for t in saved]},
        )

    async def _inject_active_todos(self, ctx: StepHookContext, nxt: WaterfallNext) -> StepHookContext:
        todos = self._store.get_todos(ctx.actor, ctx.thread_id)
        if todos:
            lines = ["## Active Thread Todo Plan"]
            for t in todos:
                lines.append(f"- [{t.status}] ({t.id}, {t.priority}) {t.content}")
            todo_block = "\n".join(lines)
            # Append to dynamic system message (index 1) if present, else insert after static prefix (index 0)
            # so index 0 stays strictly static for KV prompt caching!
            if len(ctx.messages) >= 2 and ctx.messages[1].get("role") == "system":
                if "## Active Thread Todo Plan" not in str(ctx.messages[1]["content"]):
                    ctx.messages[1] = {
                        "role": "system",
                        "content": str(ctx.messages[1]["content"]) + "\n\n" + todo_block,
                    }
            else:
                ctx.messages.insert(1, {"role": "system", "content": todo_block})
        return await nxt(ctx)
