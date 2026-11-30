"""Kernel Lifecycle Hook Engine (PluginHost) adapted from DeepSeek Harness waterfalls & Claude Code Hooks.

Hook domains:
- pre_step (waterfall): rewrite or reject input before a model step starts
- before_model (waterfall): adjust messages/tools right before LLM stream
- pre_tool_use (waterfall): inspect/sanitize args or override decision (cannot override explicit deny)
- post_tool_use (waterfall): inspect/annotate tool results (e.g., repeat-tool reminders)
- turn_stopping (serial): "goal-mode" verification before closing a turn; silent on pass, returns
  a continuation prompt on failure to drive another step within budget
"""

from __future__ import annotations

import inspect
from typing import Any

from contracts import (
    Plugin,
    StepHookContext,
    ToolHookContext,
    TurnStoppingContext,
    TurnStoppingHandler,
    WaterfallHandler,
)


class PluginHost:
    """Kernel-owned lifecycle hook dispatcher executing mounted extensions in deterministic order."""

    def __init__(self) -> None:
        self._plugins: dict[str, Plugin] = {}
        self._pre_step: list[WaterfallHandler] = []
        self._before_model: list[WaterfallHandler] = []
        self._pre_tool_use: list[WaterfallHandler] = []
        self._post_tool_use: list[WaterfallHandler] = []
        self._turn_stopping: list[TurnStoppingHandler] = []

    def mount(self, plugin: Plugin) -> None:
        if plugin.name in self._plugins:
            raise ValueError(f"Plugin {plugin.name!r} is already mounted.")
        self._plugins[plugin.name] = plugin
        plugin.setup(self)

    def list_plugins(self) -> list[str]:
        return list(self._plugins.keys())

    def on_pre_step(self, fn: WaterfallHandler) -> None:
        self._pre_step.append(fn)

    def on_before_model(self, fn: WaterfallHandler) -> None:
        self._before_model.append(fn)

    def on_pre_tool_use(self, fn: WaterfallHandler) -> None:
        self._pre_tool_use.append(fn)

    def on_post_tool_use(self, fn: WaterfallHandler) -> None:
        self._post_tool_use.append(fn)

    def on_turn_stopping(self, fn: TurnStoppingHandler) -> None:
        self._turn_stopping.append(fn)

    async def _run_waterfall(self, handlers: list[WaterfallHandler], ctx: Any) -> Any:
        async def _dispatch(idx: int, current: Any) -> Any:
            if idx >= len(handlers):
                return current
            return await handlers[idx](current, lambda nxt: _dispatch(idx + 1, nxt))

        return await _dispatch(0, ctx)

    async def run_pre_step(self, ctx: StepHookContext) -> StepHookContext:
        return await self._run_waterfall(self._pre_step, ctx)

    async def run_before_model(self, ctx: StepHookContext) -> StepHookContext:
        return await self._run_waterfall(self._before_model, ctx)

    async def run_pre_tool_use(self, ctx: ToolHookContext) -> ToolHookContext:
        return await self._run_waterfall(self._pre_tool_use, ctx)

    async def run_post_tool_use(self, ctx: ToolHookContext) -> ToolHookContext:
        return await self._run_waterfall(self._post_tool_use, ctx)

    async def run_turn_stopping(self, ctx: TurnStoppingContext) -> str | None:
        """Run serial stopping verifiers; first non-empty critique triggers a follow-up step."""
        for fn in self._turn_stopping:
            raw = fn(ctx)
            critique = await raw if inspect.isawaitable(raw) else raw
            if critique and str(critique).strip():
                return str(critique).strip()
        return None
