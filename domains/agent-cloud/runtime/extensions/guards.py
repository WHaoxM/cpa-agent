"""Repeat-tool / doom-loop guard extension adapted from DeepSeek Harness `packages/guard/repeat-tool-reminder`."""

from __future__ import annotations

import json
from collections import defaultdict

from contracts import HookRegistrar, ToolHookContext, WaterfallNext


class RepeatToolGuardPlugin:
    """Detects repeated identical tool invocations within a turn and injects a corrective reminder."""

    def __init__(self, *, warn_after: int = 3, hard_stop_after: int = 5) -> None:
        self._warn_after = max(2, warn_after)
        self._hard_stop_after = max(self._warn_after + 1, hard_stop_after)
        self._streaks: dict[str, tuple[str, int]] = defaultdict(lambda: ("", 0))

    @property
    def name(self) -> str:
        return "guard.repeat_tool_reminder"

    def setup(self, host: HookRegistrar) -> None:
        host.on_post_tool_use(self._post_tool_use)

    def _signature(self, ctx: ToolHookContext) -> str:
        canonical_args = json.dumps(ctx.call.arguments, sort_keys=True, ensure_ascii=False)
        return f"{ctx.call.tool_name}:{canonical_args}"

    async def _post_tool_use(self, ctx: ToolHookContext, nxt: WaterfallNext) -> ToolHookContext:
        if ctx.result is None:
            return await nxt(ctx)

        sig = self._signature(ctx)
        prev_sig, count = self._streaks[ctx.turn_id]
        count = count + 1 if sig == prev_sig else 1
        self._streaks[ctx.turn_id] = (sig, count)

        if count >= self._hard_stop_after:
            ctx.result.ok = False
            ctx.result.error = (
                f"Doom-loop guard halted repeated identical call to {ctx.call.tool_name!r} ({count}x)."
            )
            ctx.result.model_view += (
                f"\n\n[GUARD: Repeated identical call to `{ctx.call.tool_name}` {count} times. "
                "Stop retrying the same parameters; summarize what is known or ask the user for clarification.]"
            )
            ctx.result.ui_view = {**ctx.result.ui_view, "repeat_guard": "hard_stop", "repeat_count": count}
        elif count >= self._warn_after:
            ctx.result.model_view += (
                f"\n\n[REMINDER: You have called `{ctx.call.tool_name}` with identical arguments {count} times in a row. "
                "Change your approach, inspect a different offset/query, or conclude with current evidence.]"
            )
            ctx.result.ui_view = {**ctx.result.ui_view, "repeat_guard": "reminder", "repeat_count": count}

        return await nxt(ctx)
