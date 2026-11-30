"""Codex-style RwLock parallel/sequential tool batch scheduler (`codex-rs/core/src/tools/parallel.rs`).

Consecutive read-only (parallel-safe) tool calls within a single model step run concurrently
via asyncio.gather while preserving deterministic output order. Any mutating/external call
acquires exclusive execution order and respects PreToolUse approval pauses.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from contracts import (
    ActorScope,
    PermissionDecision,
    PermissionMode,
    ToolCallRequest,
    ToolExecutionResult,
    ToolHookContext,
    TurnBudget,
)
from services.governance import GovernancePolicy
from services.storage import ThreadStore
from services.tools import ToolContext, ToolRegistry

from .hooks import PluginHost


@dataclass(slots=True)
class ExecutedToolOutcome:
    call: ToolCallRequest
    decision: PermissionDecision
    result: ToolExecutionResult | None = None
    ask_reason: str = ""
    deny_reason: str = ""


class ParallelToolExecutor:
    """Executes parallel-safe read-only tool batches concurrently and serializes guarded/mutating calls."""

    def __init__(
        self,
        *,
        tools: ToolRegistry,
        governance: GovernancePolicy,
        store: ThreadStore,
        plugins: PluginHost,
    ) -> None:
        self._tools = tools
        self._governance = governance
        self._store = store
        self._plugins = plugins

    async def execute_one(
        self,
        *,
        actor: ActorScope,
        thread_id: str,
        turn_id: str,
        step: int,
        call: ToolCallRequest,
        mode: PermissionMode,
        budget: TurnBudget,
        subagent_depth: int,
        already_approved: bool = False,
    ) -> ExecutedToolOutcome:
        spec = self._tools.get_spec(call.tool_name)
        hook_ctx = ToolHookContext(
            actor=actor,
            thread_id=thread_id,
            turn_id=turn_id,
            step=step,
            permission_mode=mode,
            call=call,
            spec=spec,
        )
        hook_ctx = await self._plugins.run_pre_tool_use(hook_ctx)
        call = hook_ctx.call

        if spec is None:
            err = f"Unknown tool {call.tool_name!r}."
            self._store.record_audit_event(
                actor=actor,
                thread_id=thread_id,
                turn_id=turn_id,
                tool_name=call.tool_name,
                decision="deny_unknown",
                ok=False,
                duration_ms=0,
                detail={"call_id": call.call_id},
            )
            return ExecutedToolOutcome(call=call, decision=PermissionDecision.DENY, deny_reason=err)

        eval_res = self._governance.evaluate_pre_tool_use(
            actor=actor,
            mode=mode,
            tool=spec,
            arguments=call.arguments,
            thread_id=thread_id,
            already_approved=already_approved,
        )
        if eval_res.decision == PermissionDecision.ASK:
            return ExecutedToolOutcome(call=call, decision=PermissionDecision.ASK, ask_reason=eval_res.reason)
        if eval_res.decision == PermissionDecision.DENY:
            self._store.record_audit_event(
                actor=actor,
                thread_id=thread_id,
                turn_id=turn_id,
                tool_name=call.tool_name,
                decision=PermissionDecision.DENY.value,
                ok=False,
                duration_ms=0,
                detail={"call_id": call.call_id, "reason": eval_res.reason},
            )
            return ExecutedToolOutcome(call=call, decision=PermissionDecision.DENY, deny_reason=eval_res.reason)

        ctx = ToolContext(
            actor=actor,
            thread_id=thread_id,
            turn_id=turn_id,
            subagent_depth=subagent_depth,
            max_subagent_depth=budget.max_subagent_depth,
        )
        result = await self._tools.execute(
            call_id=call.call_id,
            tool_name=call.tool_name,
            ctx=ctx,
            arguments=eval_res.sanitized_args,
        )
        hook_ctx.result = result
        hook_ctx = await self._plugins.run_post_tool_use(hook_ctx)
        assert hook_ctx.result is not None
        result = hook_ctx.result

        self._store.record_audit_event(
            actor=actor,
            thread_id=thread_id,
            turn_id=turn_id,
            tool_name=call.tool_name,
            decision=PermissionDecision.ALLOW.value,
            ok=result.ok,
            duration_ms=result.duration_ms,
            detail={
                "call_id": call.call_id,
                "truncated": result.truncated,
                "spilled_file_id": result.spilled_file_id,
                "error": result.error,
            },
        )
        return ExecutedToolOutcome(call=call, decision=PermissionDecision.ALLOW, result=result)

    def partition_batches(self, calls: list[ToolCallRequest]) -> list[tuple[bool, list[ToolCallRequest]]]:
        """Group consecutive parallel-safe calls into concurrent batches; keep exclusive calls singleton."""
        batches: list[tuple[bool, list[ToolCallRequest]]] = []
        for call in calls:
            spec = self._tools.get_spec(call.tool_name)
            parallel_ok = bool(spec is not None and spec.is_parallel_safe)
            if parallel_ok and batches and batches[-1][0]:
                batches[-1][1].append(call)
            else:
                batches.append((parallel_ok, [call]))
        return batches

    async def run_parallel_batch(
        self,
        *,
        actor: ActorScope,
        thread_id: str,
        turn_id: str,
        step: int,
        calls: list[ToolCallRequest],
        mode: PermissionMode,
        budget: TurnBudget,
        subagent_depth: int,
    ) -> list[ExecutedToolOutcome]:
        """Run a batch of parallel-safe read-only tools concurrently and return outcomes in exact call order."""
        tasks = [
            self.execute_one(
                actor=actor,
                thread_id=thread_id,
                turn_id=turn_id,
                step=step,
                call=c,
                mode=mode,
                budget=budget,
                subagent_depth=subagent_depth,
                already_approved=False,
            )
            for c in calls
        ]
        return list(await asyncio.gather(*tasks))

    @staticmethod
    def outcome_to_tool_message(outcome: ExecutedToolOutcome) -> dict[str, Any]:
        if outcome.decision == PermissionDecision.DENY:
            content = json.dumps({"ok": False, "denied": True, "error": outcome.deny_reason}, ensure_ascii=False)
        elif outcome.result is not None:
            content = outcome.result.model_view
        else:
            content = json.dumps({"ok": False, "error": "Tool did not produce output."}, ensure_ascii=False)
        return {"role": "tool", "tool_call_id": outcome.call.call_id, "content": content}
