"""Controlled subagent delegation with lean TaskPacket, depth limit, and isolated budget."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from contracts import (
    ExplicitContext,
    PermissionMode,
    ToolExecutionResult,
    ToolRiskLevel,
    ToolSpec,
    TurnBudget,
    TurnRequest,
)
from services.governance import fold_events_to_public_turn
from services.tools import ToolContext, ToolRegistry

if TYPE_CHECKING:
    from .harness import AgentHarness


def register_subagent_tool(registry: ToolRegistry, harness: AgentHarness) -> None:
    """Register `delegate_subagent` with strict depth guard against infinite recursion."""

    registry.register(
        ToolSpec(
            name="delegate_subagent",
            description=(
                "Delegate a focused, bounded subtask to an isolated read-only subagent with a lean TaskPacket. "
                "Use for parallelizable research or self-contained analysis without polluting the main context."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "minLength": 1, "description": "Clear, self-contained task goal."},
                    "context": {"type": "string", "default": "", "description": "Minimal relevant facts/snippets only."},
                    "file_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": [],
                        "description": "Optional uploaded file IDs owned by the same actor.",
                    },
                },
                "required": ["goal"],
            },
            risk_level=ToolRiskLevel.READ_ONLY,
            source="builtin",
        ),
        lambda ctx, args: _handle_delegate(harness, ctx, args),
    )


async def _handle_delegate(harness: AgentHarness, ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
    if ctx.subagent_depth >= ctx.max_subagent_depth:
        err = f"Subagent recursion blocked: depth={ctx.subagent_depth} reached max_subagent_depth={ctx.max_subagent_depth}."
        return ToolExecutionResult(
            call_id="",
            tool_name="delegate_subagent",
            ok=False,
            error=err,
            model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
            ui_view={"tool": "delegate_subagent", "ok": False, "error": err},
        )

    goal = str(args.get("goal", "")).strip()
    snippet = str(args.get("context", "")).strip()
    file_ids = [str(f) for f in (args.get("file_ids") or []) if str(f).strip()]
    if not goal:
        err = "Subagent goal must be non-empty."
        return ToolExecutionResult(
            call_id="",
            tool_name="delegate_subagent",
            ok=False,
            error=err,
            model_view=json.dumps({"ok": False, "error": err}, ensure_ascii=False),
            ui_view={"tool": "delegate_subagent", "ok": False, "error": err},
        )

    sub_thread = harness.store.create_thread(
        ctx.actor,
        app_id="subagent",
        title=f"Subtask: {goal[:40]}",
        permission_mode=PermissionMode.READONLY,
        metadata={"parent_thread_id": ctx.thread_id, "parent_turn_id": ctx.turn_id, "depth": ctx.subagent_depth + 1},
    )
    prompt_body = f"Task Goal:\n{goal}" + (f"\n\nProvided Context:\n{snippet}" if snippet else "")
    sub_req = TurnRequest(
        actor=ctx.actor,
        thread_id=sub_thread.thread_id,
        app_id="subagent",
        explicit_context=ExplicitContext(message=prompt_body, file_ids=file_ids),
        permission_mode=PermissionMode.READONLY,
        budget=TurnBudget(
            max_steps=4,
            max_tool_calls=6,
            max_subagent_depth=ctx.max_subagent_depth,
        ),
    )

    events = [
        ev
        async for ev in harness.run_turn_stream(
            sub_req,
            subagent_depth=ctx.subagent_depth + 1,
            include_memory=False,  # Subagents never inherit cross-session LTM directly
        )
    ]
    folded = fold_events_to_public_turn(
        thread_id=sub_thread.thread_id,
        turn_id=events[0].turn_id if events else "unknown",
        events=events,
    )
    payload = {
        "ok": folded.status.value in {"completed", "partial"},
        "sub_thread_id": sub_thread.thread_id,
        "status": folded.status.value,
        "result": folded.reply,
        "steps": folded.steps,
        "usage": folded.usage.model_dump(),
    }
    return ToolExecutionResult(
        call_id="",
        tool_name="delegate_subagent",
        ok=bool(payload["ok"]),
        error=folded.error,
        model_view=json.dumps(payload, ensure_ascii=False),
        ui_view={
            "tool": "delegate_subagent",
            "ok": payload["ok"],
            "sub_thread_id": sub_thread.thread_id,
            "goal": goal[:120],
            "status": folded.status.value,
            "steps": folded.steps,
        },
    )
