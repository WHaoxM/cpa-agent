"""Thin, composable async AgentHarness wired to PluginHost, ParallelToolExecutor, and 3-stage Compaction."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from contracts import (
    ActorScope,
    ApprovalRequest,
    ApprovalResolution,
    CompactionRecord,
    EventType,
    ItemEvent,
    ItemType,
    PermissionDecision,
    PermissionMode,
    PublicTurn,
    StepHookContext,
    ToolCallRequest,
    Turn,
    TurnBudget,
    TurnRequest,
    TurnStatus,
    TurnStoppingContext,
    UserInputQuestion,
    UserInputRequest,
    UserInputResponse,
)
from services.governance import GovernancePolicy, fold_events_to_public_turn, redact_sensitive_text
from services.memory import ExternalMemoryProvider, FileMemoryService, MemoryReflector
from services.model import ModelProvider
from services.storage import ThreadStore
from services.tools import ToolRegistry

from .compaction import (
    compact_turns,
    compact_turns_with_llm,
    prune_stale_tool_results,
    should_compact,
)
from .context_builder import ContextBuilder, estimate_tokens
from .hooks import PluginHost
from .tool_executor import ExecutedToolOutcome, ParallelToolExecutor


class AgentHarness:
    """Domain-agnostic async Agent execution harness with plugin hooks & parallel tool execution."""

    def __init__(
        self,
        *,
        model: ModelProvider,
        store: ThreadStore,
        context_builder: ContextBuilder,
        tools: ToolRegistry,
        governance: GovernancePolicy,
        system_prompt_resolver: Any,
        plugins: PluginHost | None = None,
        use_llm_compaction: bool = False,
        memory: FileMemoryService | None = None,
        external_memory: ExternalMemoryProvider | None = None,
        memory_reflector: MemoryReflector | None = None,
    ) -> None:
        self.model = model
        self.store = store
        self.context_builder = context_builder
        self.tools = tools
        self.governance = governance
        self.plugins = plugins or PluginHost()
        self.use_llm_compaction = use_llm_compaction
        self._memory = memory
        self._external_memory = external_memory
        self._memory_reflector = memory_reflector
        self._resolve_system_prompt = system_prompt_resolver
        self._executor = ParallelToolExecutor(
            tools=tools,
            governance=governance,
            store=store,
            plugins=self.plugins,
        )
        self._cancel_flags: dict[str, asyncio.Event] = {}

    def cancel_turn(self, turn_id: str) -> bool:
        flag = self._cancel_flags.get(turn_id)
        if flag is None:
            return False
        flag.set()
        return True

    def _emit(
        self,
        *,
        thread_id: str,
        turn_id: str,
        event_type: EventType,
        item_id: str | None = None,
        item_type: ItemType | None = None,
        delta: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> ItemEvent:
        seq = self.store.next_event_seq(thread_id)
        ev = ItemEvent(
            seq=seq,
            thread_id=thread_id,
            turn_id=turn_id,
            event_type=event_type,
            item_id=item_id,
            item_type=item_type,
            delta=delta,
            payload=payload or {},
        )
        return self.store.append_event(ev)

    async def compact_thread_now(
        self,
        actor: ActorScope,
        thread_id: str,
        *,
        preserve_tail_turns: int = 1,
        use_llm: bool | None = None,
    ) -> CompactionRecord | None:
        """Explicit manual /compact command (DSH `command-compact` semantics)."""
        thread = self.store.get_thread(actor, thread_id)
        if thread is None:
            raise PermissionError(f"Thread {thread_id!r} not found or not owned by caller.")
        all_turns = self.store.list_turns(actor, thread_id)
        eligible = [t for t in all_turns if t.status in {TurnStatus.COMPLETED, TurnStatus.PARTIAL}]
        if len(eligible) <= preserve_tail_turns:
            return None
        prev = self.store.get_latest_compaction(actor, thread_id)
        llm_mode = self.use_llm_compaction if use_llm is None else use_llm
        if llm_mode:
            record, _, mode_used = await compact_turns_with_llm(
                model=self.model,
                thread_id=thread_id,
                history_turns=all_turns,
                previous_compaction=prev,
                trigger_reason="manual_compact",
                preserve_tail_turns=preserve_tail_turns,
            )
        else:
            record, _ = compact_turns(
                thread_id=thread_id,
                history_turns=all_turns,
                previous_compaction=prev,
                trigger_reason="manual_compact",
                preserve_tail_turns=preserve_tail_turns,
            )
            mode_used = "deterministic"
        self.store.save_compaction(actor, record)
        self._emit(
            thread_id=thread_id,
            turn_id="manual_compact",
            event_type=EventType.COMPACTION_APPLIED,
            payload={
                "compaction_id": record.compaction_id,
                "compacted_turns": record.compacted_message_count,
                "preserved_tail": record.preserved_tail_count,
                "mode": mode_used,
                "reason": record.trigger_reason,
            },
        )
        return record

    async def run_turn(self, request: TurnRequest, *, include_memory: bool = True) -> PublicTurn:
        """Execute a turn to completion (or approval pause) and return folded PublicTurn."""
        events = [ev async for ev in self.run_turn_stream(request, include_memory=include_memory)]
        turn_id = events[0].turn_id if events else "unknown"
        return fold_events_to_public_turn(thread_id=request.thread_id, turn_id=turn_id, events=events)

    async def run_turn_stream(
        self,
        request: TurnRequest,
        *,
        subagent_depth: int = 0,
        include_memory: bool = True,
    ) -> AsyncIterator[ItemEvent]:
        """Run a turn as a true incremental ItemEvent stream with persistence, compaction, and hooks."""
        thread = self.store.get_thread(request.actor, request.thread_id)
        if thread is None:
            raise PermissionError(f"Thread {request.thread_id!r} not found or not owned by caller.")

        if request.idempotency_key:
            existing = self.store.get_turn_by_idempotency_key(
                request.actor, request.thread_id, request.idempotency_key
            )
            if existing is not None:
                for ev in self.store.list_events(request.actor, request.thread_id, turn_id=existing.turn_id):
                    yield ev
                return

        mode = request.permission_mode or thread.permission_mode
        turn_id = f"trn_{uuid.uuid4().hex[:16]}"
        turn = Turn(
            turn_id=turn_id,
            thread_id=thread.thread_id,
            owner_key=request.actor.owner_key,
            app_id=request.app_id,
            status=TurnStatus.RUNNING,
            user_message=request.explicit_context.message,
            idempotency_key=request.idempotency_key,
        )
        self.store.create_turn(turn)
        cancel_flag = asyncio.Event()
        self._cancel_flags[turn_id] = cancel_flag

        try:
            yield self._emit(
                thread_id=thread.thread_id,
                turn_id=turn_id,
                event_type=EventType.TURN_STARTED,
                payload={"app_id": request.app_id, "permission_mode": mode.value},
            )

            all_turns = [t for t in self.store.list_turns(request.actor, thread.thread_id) if t.turn_id != turn_id]
            latest_compaction = self.store.get_latest_compaction(request.actor, thread.thread_id)
            base_prompt = self._resolve_system_prompt(request.app_id)

            # Hermes frozen-snapshot pattern: capture curated memory once at thread start so
            # mid-session writes persist immediately without invalidating the thread's KV prefix cache.
            frozen_snapshot: str | None = None
            if include_memory:
                frozen_snapshot = self.store.get_thread_memory_snapshot(request.actor, thread.thread_id)
                if frozen_snapshot is None and self._memory is not None:
                    frozen_snapshot = self.context_builder.build_frozen_memory_block(request.actor)
                    self.store.set_thread_memory_snapshot(request.actor, thread.thread_id, frozen_snapshot)

            assembled = await self.context_builder.build(
                actor=request.actor,
                base_system_prompt=base_prompt,
                history_turns=all_turns,
                latest_compaction=latest_compaction,
                explicit_context=request.explicit_context,
                implicit_context=request.implicit_context,
                budget=request.budget.context,
                include_memory=include_memory,
                frozen_memory_snapshot=frozen_snapshot,
            )

            last_prompt_tokens = all_turns[-1].usage.prompt_tokens if all_turns else 0
            trigger_compact, reason = should_compact(
                estimated_tokens=assembled.estimated_tokens,
                last_authoritative_prompt_tokens=last_prompt_tokens,
                budget=request.budget.context,
                history_turn_count=len(all_turns),
            )
            if trigger_compact:
                if self.use_llm_compaction:
                    record, preserved_tail, cmp_mode = await compact_turns_with_llm(
                        model=self.model,
                        thread_id=thread.thread_id,
                        history_turns=all_turns,
                        previous_compaction=latest_compaction,
                        trigger_reason=reason,
                    )
                else:
                    record, preserved_tail = compact_turns(
                        thread_id=thread.thread_id,
                        history_turns=all_turns,
                        previous_compaction=latest_compaction,
                        trigger_reason=reason,
                    )
                    cmp_mode = "deterministic"
                self.store.save_compaction(request.actor, record)
                yield self._emit(
                    thread_id=thread.thread_id,
                    turn_id=turn_id,
                    event_type=EventType.COMPACTION_APPLIED,
                    payload={
                        "compaction_id": record.compaction_id,
                        "compacted_turns": record.compacted_message_count,
                        "preserved_tail": record.preserved_tail_count,
                        "mode": cmp_mode,
                        "reason": record.trigger_reason,
                    },
                )
                assembled = await self.context_builder.build(
                    actor=request.actor,
                    base_system_prompt=base_prompt,
                    history_turns=preserved_tail,
                    latest_compaction=record,
                    explicit_context=request.explicit_context,
                    implicit_context=request.implicit_context,
                    budget=request.budget.context,
                    include_memory=include_memory,
                    frozen_memory_snapshot=frozen_snapshot,
                )

            if not assembled.complete:
                yield self._emit(
                    thread_id=thread.thread_id,
                    turn_id=turn_id,
                    event_type=EventType.ITEM_COMPLETED,
                    item_id=f"ntc_{uuid.uuid4().hex[:10]}",
                    item_type=ItemType.NOTICE,
                    payload={
                        "kind": "context_partial",
                        "truncated_slots": assembled.truncated_slots,
                        "documents": assembled.document_notices,
                    },
                )

            async for ev in self._execute_loop(
                actor=request.actor,
                turn=turn,
                messages=assembled.messages,
                mode=mode,
                budget=request.budget,
                model_override=request.model_override,
                subagent_depth=subagent_depth,
                cancel_flag=cancel_flag,
                starting_step=0,
                tool_calls_used=0,
            ):
                yield ev
        finally:
            self._cancel_flags.pop(turn_id, None)

    async def resolve_approval_stream(
        self,
        *,
        actor: ActorScope,
        resolution: ApprovalResolution,
    ) -> AsyncIterator[ItemEvent]:
        """Resume a turn paused at APPROVAL_REQUIRED after user approves or rejects the tool call."""
        loaded = self.store.get_pending_approval(actor, resolution.approval_id)
        if loaded is None:
            raise PermissionError(f"Approval {resolution.approval_id!r} not found or not owned by caller.")
        approval, state = loaded
        if approval.status != "pending":
            raise ValueError(f"Approval {resolution.approval_id!r} is already {approval.status}.")

        resolved = self.store.resolve_approval(actor, resolution.approval_id, approved=resolution.approved)
        if resolved is None:
            raise ValueError(f"Approval {resolution.approval_id!r} could not be resolved.")

        turn = self.store.get_turn(actor, approval.turn_id)
        if turn is None:
            raise RuntimeError(f"Turn {approval.turn_id!r} missing for approval {approval.approval_id!r}.")

        if resolution.approved and resolution.scope == "session":
            self.governance.grant_session_approval(actor, turn.thread_id, approval.tool_name)

        turn.status = TurnStatus.RUNNING
        self.store.update_turn(turn)
        cancel_flag = asyncio.Event()
        self._cancel_flags[turn.turn_id] = cancel_flag

        try:
            yield self._emit(
                thread_id=turn.thread_id,
                turn_id=turn.turn_id,
                event_type=EventType.APPROVAL_RESOLVED,
                item_id=approval.approval_id,
                item_type=ItemType.APPROVAL_REQUEST,
                payload={
                    "approval_id": approval.approval_id,
                    "tool_name": approval.tool_name,
                    "approved": resolution.approved,
                    "scope": resolution.scope,
                    "reason": resolution.reason,
                },
            )

            messages: list[dict[str, Any]] = list(state["messages"])
            mode = PermissionMode(state["permission_mode"])
            budget = TurnBudget.model_validate(state["budget"])
            model_override = state.get("model_override")
            subagent_depth = int(state.get("subagent_depth", 0))
            step = int(state.get("step", 1))
            tool_calls_used = int(state.get("tool_calls_used", 0))
            pending_calls = [ToolCallRequest.model_validate(c) for c in state["pending_calls"]]

            first_call = pending_calls[0]
            remaining_calls = pending_calls[1:]

            if resolution.approved:
                yield self._emit(
                    thread_id=turn.thread_id,
                    turn_id=turn.turn_id,
                    event_type=EventType.ITEM_STARTED,
                    item_id=first_call.call_id,
                    item_type=ItemType.TOOL_CALL,
                    payload={"call_id": first_call.call_id, "tool": first_call.tool_name},
                )
                outcome = await self._executor.execute_one(
                    actor=actor,
                    thread_id=turn.thread_id,
                    turn_id=turn.turn_id,
                    step=step,
                    call=first_call,
                    mode=mode,
                    budget=budget,
                    subagent_depth=subagent_depth,
                    already_approved=True,
                )
                yield self._emit_outcome_event(turn, outcome)
                messages.append(self._executor.outcome_to_tool_message(outcome))
                tool_calls_used += 1
            else:
                deny_msg = f"User rejected execution of {first_call.tool_name!r}." + (
                    f" Reason: {resolution.reason}" if resolution.reason else ""
                )
                self.store.record_audit_event(
                    actor=actor,
                    thread_id=turn.thread_id,
                    turn_id=turn.turn_id,
                    tool_name=first_call.tool_name,
                    decision="rejected_by_user",
                    ok=False,
                    duration_ms=0,
                    detail={"call_id": first_call.call_id, "reason": resolution.reason},
                )
                yield self._emit(
                    thread_id=turn.thread_id,
                    turn_id=turn.turn_id,
                    event_type=EventType.ITEM_COMPLETED,
                    item_id=first_call.call_id,
                    item_type=ItemType.TOOL_CALL,
                    payload={
                        "call_id": first_call.call_id,
                        "tool": first_call.tool_name,
                        "ok": False,
                        "rejected": True,
                        "error": deny_msg,
                    },
                )
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": first_call.call_id,
                        "content": json.dumps({"ok": False, "rejected_by_user": True, "error": deny_msg}, ensure_ascii=False),
                    }
                )

            if remaining_calls:
                paused = False
                async for ev_or_pause in self._dispatch_tool_calls(
                    actor=actor,
                    turn=turn,
                    step_tool_calls=remaining_calls,
                    messages=messages,
                    mode=mode,
                    budget=budget,
                    model_override=model_override,
                    subagent_depth=subagent_depth,
                    step=step,
                    tool_calls_used=tool_calls_used,
                ):
                    if ev_or_pause == "__PAUSED__":
                        paused = True
                        break
                    if ev_or_pause == "__BUDGET__":
                        return
                    assert isinstance(ev_or_pause, ItemEvent)
                    yield ev_or_pause
                if paused:
                    return
                tool_calls_used += len(remaining_calls)

            async for ev in self._execute_loop(
                actor=actor,
                turn=turn,
                messages=messages,
                mode=mode,
                budget=budget,
                model_override=model_override,
                subagent_depth=subagent_depth,
                cancel_flag=cancel_flag,
                starting_step=step,
                tool_calls_used=tool_calls_used,
            ):
                yield ev
        finally:
            self._cancel_flags.pop(turn.turn_id, None)

    async def resolve_user_input(
        self,
        *,
        actor: ActorScope,
        response: UserInputResponse,
    ) -> PublicTurn:
        """Non-streaming convenience wrapper around `resolve_user_input_stream`."""
        events: list[ItemEvent] = []
        thread_id = ""
        turn_id = ""
        async for ev in self.resolve_user_input_stream(actor=actor, response=response):
            thread_id = ev.thread_id
            turn_id = ev.turn_id
            events.append(ev)
        full_events = self.store.list_events(actor, turn_id=turn_id, thread_id=thread_id)
        return fold_events_to_public_turn(thread_id=thread_id, turn_id=turn_id, events=full_events)

    async def resolve_user_input_stream(
        self,
        *,
        actor: ActorScope,
        response: UserInputResponse,
    ) -> AsyncIterator[ItemEvent]:
        """Resume a turn paused on `ask_user` (survives process restarts via SQLite `user_inputs`)."""
        loaded = self.store.get_pending_user_input(actor, response.input_id)
        if loaded is None:
            raise PermissionError(f"Pending user input {response.input_id!r} not found or access denied.")
        req, resume_state = loaded
        resolved = self.store.resolve_user_input(actor, response.input_id, answers=response.answers)
        if resolved is None:
            raise RuntimeError(f"User input {response.input_id!r} was already resolved.")

        turn = self.store.get_turn(actor, req.turn_id)
        if turn is None:
            raise PermissionError(f"Turn {req.turn_id!r} not found.")

        cancel_flag = asyncio.Event()
        self._cancel_flags[turn.turn_id] = cancel_flag
        try:
            turn.status = TurnStatus.RUNNING
            self.store.update_turn(turn)

            yield self._emit(
                thread_id=turn.thread_id,
                turn_id=turn.turn_id,
                event_type=EventType.INPUT_RESOLVED,
                item_id=req.input_id,
                item_type=ItemType.USER_INPUT,
                payload={"input_id": req.input_id, "answers": resolved.answers},
            )

            messages: list[dict[str, Any]] = list(resume_state["messages"])
            mode = PermissionMode(resume_state["mode"])
            budget = TurnBudget.model_validate(resume_state["budget"])
            model_override = resume_state.get("model_override")
            subagent_depth = int(resume_state.get("subagent_depth", 0))
            step = int(resume_state.get("step", 1))
            tool_calls_used = int(resume_state.get("tool_calls_used", 0))
            pending_calls = [ToolCallRequest.model_validate(c) for c in resume_state["pending_calls"]]

            first_call = pending_calls[0]
            remaining_calls = pending_calls[1:]

            # Feed the user's real answers back as the ask_user tool output to the model.
            tool_payload = {"ok": True, "input_id": req.input_id, "answers": response.answers}
            yield self._emit(
                thread_id=turn.thread_id,
                turn_id=turn.turn_id,
                event_type=EventType.ITEM_COMPLETED,
                item_id=first_call.call_id,
                item_type=ItemType.TOOL_CALL,
                payload={
                    "call_id": first_call.call_id,
                    "tool": "ask_user",
                    "ok": True,
                    "ui_view": {"tool": "ask_user", "ok": True, "input_id": req.input_id, "answers": resolved.answers},
                },
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": first_call.call_id,
                    "content": json.dumps(tool_payload, ensure_ascii=False),
                }
            )
            tool_calls_used += 1

            if remaining_calls:
                paused = False
                async for ev_or_pause in self._dispatch_tool_calls(
                    actor=actor,
                    turn=turn,
                    step_tool_calls=remaining_calls,
                    messages=messages,
                    mode=mode,
                    budget=budget,
                    model_override=model_override,
                    subagent_depth=subagent_depth,
                    step=step,
                    tool_calls_used=tool_calls_used,
                ):
                    if ev_or_pause == "__PAUSED__":
                        paused = True
                        break
                    if ev_or_pause == "__BUDGET__":
                        return
                    assert isinstance(ev_or_pause, ItemEvent)
                    yield ev_or_pause
                if paused:
                    return
                tool_calls_used += len(remaining_calls)

            async for ev in self._execute_loop(
                actor=actor,
                turn=turn,
                messages=messages,
                mode=mode,
                budget=budget,
                model_override=model_override,
                subagent_depth=subagent_depth,
                cancel_flag=cancel_flag,
                starting_step=step,
                tool_calls_used=tool_calls_used,
            ):
                yield ev
        finally:
            self._cancel_flags.pop(turn.turn_id, None)

    async def resolve_approval(self, *, actor: ActorScope, resolution: ApprovalResolution) -> PublicTurn:
        events = [ev async for ev in self.resolve_approval_stream(actor=actor, resolution=resolution)]
        turn_id = events[0].turn_id if events else "unknown"
        thread_id = events[0].thread_id if events else "unknown"
        all_turn_events = self.store.list_events(actor, thread_id, turn_id=turn_id)
        return fold_events_to_public_turn(thread_id=thread_id, turn_id=turn_id, events=all_turn_events)

    async def _execute_loop(
        self,
        *,
        actor: ActorScope,
        turn: Turn,
        messages: list[dict[str, Any]],
        mode: PermissionMode,
        budget: TurnBudget,
        model_override: str | None,
        subagent_depth: int,
        cancel_flag: asyncio.Event,
        starting_step: int,
        tool_calls_used: int,
    ) -> AsyncIterator[ItemEvent]:
        step = starting_step

        try:
            while step < budget.max_steps:
                if cancel_flag.is_set():
                    turn.status = TurnStatus.CANCELLED
                    self.store.update_turn(turn)
                    yield self._emit(
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        event_type=EventType.TURN_CANCELLED,
                        payload={"steps": step, "usage": turn.usage.model_dump()},
                    )
                    return

                step += 1
                turn.steps = step

                # Stage 1 mid-turn pressure relief: prune stale bulky tool results before model call.
                effective_window = max(512, budget.context.max_context_tokens - budget.context.reserve_output_tokens)
                mid_est = sum(estimate_tokens(str(m.get("content", ""))) for m in messages)
                if step > 1 and mid_est > int(effective_window * budget.context.compaction_trigger_ratio):
                    prune_report = prune_stale_tool_results(messages)
                    if prune_report.pruned_count > 0:
                        yield self._emit(
                            thread_id=turn.thread_id,
                            turn_id=turn.turn_id,
                            event_type=EventType.ITEM_COMPLETED,
                            item_id=f"ntc_{uuid.uuid4().hex[:10]}",
                            item_type=ItemType.NOTICE,
                            payload={
                                "kind": "tool_results_pruned",
                                "pruned_count": prune_report.pruned_count,
                                "chars_removed": prune_report.chars_removed,
                            },
                        )

                # Refresh visible tools each step so on-demand MCP `load_tools` immediately becomes visible!
                visible_tools = [t for t in self.tools.list_specs() if self.governance.is_tool_visible(t, mode)]
                step_ctx = StepHookContext(
                    actor=actor,
                    thread_id=turn.thread_id,
                    turn_id=turn.turn_id,
                    step=step,
                    permission_mode=mode,
                    messages=messages,
                    tools=visible_tools,
                )
                step_ctx = await self.plugins.run_pre_step(step_ctx)
                step_ctx = await self.plugins.run_before_model(step_ctx)
                messages = step_ctx.messages
                visible_tools = step_ctx.tools

                msg_item_id = f"msg_{uuid.uuid4().hex[:10]}"
                rsn_item_id = f"rsn_{uuid.uuid4().hex[:10]}"
                step_text: list[str] = []
                step_reasoning: list[str] = []
                step_tool_calls: list[ToolCallRequest] = []
                msg_started = False
                rsn_started = False

                async for chunk in self.model.stream_chat(
                    messages=messages,
                    tools=visible_tools,
                    model=model_override,
                    max_tokens=budget.context.reserve_output_tokens,
                ):
                    if cancel_flag.is_set():
                        turn.status = TurnStatus.CANCELLED
                        self.store.update_turn(turn)
                        yield self._emit(
                            thread_id=turn.thread_id,
                            turn_id=turn.turn_id,
                            event_type=EventType.TURN_CANCELLED,
                            payload={"steps": step, "usage": turn.usage.model_dump()},
                        )
                        return

                    if chunk.kind == "reasoning_delta" and chunk.text:
                        if not rsn_started:
                            rsn_started = True
                            yield self._emit(
                                thread_id=turn.thread_id,
                                turn_id=turn.turn_id,
                                event_type=EventType.ITEM_STARTED,
                                item_id=rsn_item_id,
                                item_type=ItemType.REASONING_SUMMARY,
                            )
                        step_reasoning.append(chunk.text)
                        yield self._emit(
                            thread_id=turn.thread_id,
                            turn_id=turn.turn_id,
                            event_type=EventType.ITEM_DELTA,
                            item_id=rsn_item_id,
                            item_type=ItemType.REASONING_SUMMARY,
                            delta=chunk.text,
                        )
                    elif chunk.kind == "text_delta" and chunk.text:
                        if not msg_started:
                            msg_started = True
                            yield self._emit(
                                thread_id=turn.thread_id,
                                turn_id=turn.turn_id,
                                event_type=EventType.ITEM_STARTED,
                                item_id=msg_item_id,
                                item_type=ItemType.MESSAGE,
                            )
                        step_text.append(chunk.text)
                        yield self._emit(
                            thread_id=turn.thread_id,
                            turn_id=turn.turn_id,
                            event_type=EventType.ITEM_DELTA,
                            item_id=msg_item_id,
                            item_type=ItemType.MESSAGE,
                            delta=chunk.text,
                        )
                    elif chunk.kind == "tool_call" and chunk.tool_call is not None:
                        step_tool_calls.append(chunk.tool_call)
                    elif chunk.kind == "usage" and chunk.usage is not None:
                        turn.usage = turn.usage.add(chunk.usage)

                if rsn_started:
                    full_rsn = "".join(step_reasoning)
                    turn.reasoning_summary = (turn.reasoning_summary + "\n" + full_rsn).strip()
                    yield self._emit(
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        event_type=EventType.ITEM_COMPLETED,
                        item_id=rsn_item_id,
                        item_type=ItemType.REASONING_SUMMARY,
                        payload={"text": redact_sensitive_text(full_rsn)},
                    )
                if msg_started:
                    full_msg = "".join(step_text)
                    turn.reply = (turn.reply + full_msg) if turn.reply else full_msg
                    yield self._emit(
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        event_type=EventType.ITEM_COMPLETED,
                        item_id=msg_item_id,
                        item_type=ItemType.MESSAGE,
                        payload={"text": redact_sensitive_text(full_msg)},
                    )

                if not step_tool_calls:
                    # Goal-mode `turn_stopping` verification hook: stay silent on pass, continue if critique returned.
                    if step < budget.max_steps:
                        critique = await self.plugins.run_turn_stopping(
                            TurnStoppingContext(
                                actor=actor,
                                thread_id=turn.thread_id,
                                turn_id=turn.turn_id,
                                step=step,
                                reply=turn.reply,
                                tool_calls_count=tool_calls_used,
                            )
                        )
                        if critique:
                            messages.append({"role": "assistant", "content": "".join(step_text)})
                            messages.append({"role": "user", "content": f"[Verification check failed]: {critique}"})
                            yield self._emit(
                                thread_id=turn.thread_id,
                                turn_id=turn.turn_id,
                                event_type=EventType.ITEM_COMPLETED,
                                item_id=f"ntc_{uuid.uuid4().hex[:10]}",
                                item_type=ItemType.NOTICE,
                                payload={"kind": "turn_stopping_continue", "critique": critique},
                            )
                            continue

                    turn.status = TurnStatus.COMPLETED
                    self.store.update_turn(turn)
                    if self._external_memory is not None and subagent_depth == 0:
                        try:
                            await self._external_memory.sync_turn(
                                actor,
                                thread_id=turn.thread_id,
                                turn_id=turn.turn_id,
                                user_message=turn.user_message,
                                assistant_reply=turn.reply,
                            )
                        except Exception:
                            pass
                    if self._memory_reflector is not None and subagent_depth == 0:
                        self._memory_reflector.enqueue_turn(
                            actor=actor,
                            thread_id=turn.thread_id,
                            turn_id=turn.turn_id,
                            user_message=turn.user_message,
                            reply=turn.reply,
                        )
                    yield self._emit(
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        event_type=EventType.TURN_COMPLETED,
                        payload={
                            "status": TurnStatus.COMPLETED.value,
                            "steps": step,
                            "usage": turn.usage.model_dump(),
                        },
                    )
                    return

                messages.append(
                    {
                        "role": "assistant",
                        "content": "".join(step_text) or None,
                        "tool_calls": [
                            {
                                "id": tc.call_id,
                                "type": "function",
                                "function": {
                                    "name": tc.tool_name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in step_tool_calls
                        ],
                    }
                )

                paused = False
                budget_hit = False
                async for ev_or_ctrl in self._dispatch_tool_calls(
                    actor=actor,
                    turn=turn,
                    step_tool_calls=step_tool_calls,
                    messages=messages,
                    mode=mode,
                    budget=budget,
                    model_override=model_override,
                    subagent_depth=subagent_depth,
                    step=step,
                    tool_calls_used=tool_calls_used,
                ):
                    if ev_or_ctrl == "__PAUSED__":
                        paused = True
                        break
                    if ev_or_ctrl == "__BUDGET__":
                        budget_hit = True
                        break
                    assert isinstance(ev_or_ctrl, ItemEvent)
                    yield ev_or_ctrl
                if paused or budget_hit:
                    return
                tool_calls_used += len(step_tool_calls)

            turn.status = TurnStatus.PARTIAL
            self.store.update_turn(turn)
            yield self._emit(
                thread_id=turn.thread_id,
                turn_id=turn.turn_id,
                event_type=EventType.ITEM_COMPLETED,
                item_id=f"ntc_{uuid.uuid4().hex[:10]}",
                item_type=ItemType.NOTICE,
                payload={"kind": "max_steps_reached", "max_steps": budget.max_steps},
            )
            yield self._emit(
                thread_id=turn.thread_id,
                turn_id=turn.turn_id,
                event_type=EventType.TURN_COMPLETED,
                payload={
                    "status": TurnStatus.PARTIAL.value,
                    "steps": step,
                    "usage": turn.usage.model_dump(),
                },
            )
        except Exception as exc:
            turn.status = TurnStatus.FAILED
            turn.error = f"{type(exc).__name__}: {exc}"
            self.store.update_turn(turn)
            yield self._emit(
                thread_id=turn.thread_id,
                turn_id=turn.turn_id,
                event_type=EventType.TURN_FAILED,
                payload={"error": turn.error, "steps": step, "usage": turn.usage.model_dump()},
            )

    async def _dispatch_tool_calls(
        self,
        *,
        actor: ActorScope,
        turn: Turn,
        step_tool_calls: list[ToolCallRequest],
        messages: list[dict[str, Any]],
        mode: PermissionMode,
        budget: TurnBudget,
        model_override: str | None,
        subagent_depth: int,
        step: int,
        tool_calls_used: int,
    ) -> AsyncIterator[ItemEvent | str]:
        """Execute batches via Codex-style parallel/sequential scheduler."""
        consumed = 0
        batches = self._executor.partition_batches(step_tool_calls)
        for is_parallel, batch in batches:
            if tool_calls_used + consumed + len(batch) > budget.max_tool_calls:
                remaining_allowance = max(0, budget.max_tool_calls - (tool_calls_used + consumed))
                if remaining_allowance == 0:
                    turn.status = TurnStatus.PARTIAL
                    self.store.update_turn(turn)
                    yield self._emit(
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        event_type=EventType.ITEM_COMPLETED,
                        item_id=f"ntc_{uuid.uuid4().hex[:10]}",
                        item_type=ItemType.NOTICE,
                        payload={"kind": "tool_budget_exhausted", "max_tool_calls": budget.max_tool_calls},
                    )
                    yield self._emit(
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        event_type=EventType.TURN_COMPLETED,
                        payload={"status": TurnStatus.PARTIAL.value, "steps": step, "usage": turn.usage.model_dump()},
                    )
                    yield "__BUDGET__"
                    return
                batch = batch[:remaining_allowance]

            if is_parallel and len(batch) > 1:
                for c in batch:
                    yield self._emit(
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        event_type=EventType.ITEM_STARTED,
                        item_id=c.call_id,
                        item_type=ItemType.TOOL_CALL,
                        payload={"call_id": c.call_id, "tool": c.tool_name, "parallel": True},
                    )
                outcomes = await self._executor.run_parallel_batch(
                    actor=actor,
                    thread_id=turn.thread_id,
                    turn_id=turn.turn_id,
                    step=step,
                    calls=batch,
                    mode=mode,
                    budget=budget,
                    subagent_depth=subagent_depth,
                )
                for idx_in_batch, outcome in enumerate(outcomes):
                    if outcome.decision == PermissionDecision.ASK:
                        async for ev in self._pause_for_approval(
                            actor=actor,
                            turn=turn,
                            call=outcome.call,
                            reason=outcome.ask_reason,
                            messages=messages,
                            mode=mode,
                            budget=budget,
                            model_override=model_override,
                            subagent_depth=subagent_depth,
                            step=step,
                            tool_calls_used=tool_calls_used + consumed + idx_in_batch,
                            pending_calls=step_tool_calls[consumed + idx_in_batch :],
                        ):
                            yield ev
                        yield "__PAUSED__"
                        return
                    yield self._emit_outcome_event(turn, outcome)
                    if outcome.result and outcome.result.ok and isinstance(outcome.result.ui_view.get("ui_card"), dict):
                        yield self._emit(
                            thread_id=turn.thread_id,
                            turn_id=turn.turn_id,
                            event_type=EventType.ITEM_COMPLETED,
                            item_id=f"card_{uuid.uuid4().hex[:10]}",
                            item_type=ItemType.UI_CARD,
                            payload=dict(outcome.result.ui_view["ui_card"]),
                        )
                    messages.append(self._executor.outcome_to_tool_message(outcome))
                consumed += len(batch)
            else:
                for c in batch:
                    # Intercept Codex-style `ask_user` before execution to pause turn & persist UserInputRequest.
                    if c.tool_name == "ask_user":
                        async for ev in self._pause_for_user_input(
                            actor=actor,
                            turn=turn,
                            call=c,
                            messages=messages,
                            mode=mode,
                            budget=budget,
                            model_override=model_override,
                            subagent_depth=subagent_depth,
                            step=step,
                            tool_calls_used=tool_calls_used + consumed,
                            pending_calls=step_tool_calls[consumed:],
                        ):
                            yield ev
                        yield "__PAUSED__"
                        return

                    # Pre-check approval before emitting ITEM_STARTED so paused calls don't look started.
                    spec = self.tools.get_spec(c.tool_name)
                    if spec is not None:
                        pre = self.governance.evaluate_pre_tool_use(
                            actor=actor, mode=mode, tool=spec, arguments=c.arguments, thread_id=turn.thread_id
                        )
                        if pre.decision == PermissionDecision.ASK:
                            async for ev in self._pause_for_approval(
                                actor=actor,
                                turn=turn,
                                call=c,
                                reason=pre.reason,
                                messages=messages,
                                mode=mode,
                                budget=budget,
                                model_override=model_override,
                                subagent_depth=subagent_depth,
                                step=step,
                                tool_calls_used=tool_calls_used + consumed,
                                pending_calls=step_tool_calls[consumed:],
                            ):
                                yield ev
                            yield "__PAUSED__"
                            return

                    yield self._emit(
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        event_type=EventType.ITEM_STARTED,
                        item_id=c.call_id,
                        item_type=ItemType.TOOL_CALL,
                        payload={"call_id": c.call_id, "tool": c.tool_name, "parallel": False},
                    )
                    outcome = await self._executor.execute_one(
                        actor=actor,
                        thread_id=turn.thread_id,
                        turn_id=turn.turn_id,
                        step=step,
                        call=c,
                        mode=mode,
                        budget=budget,
                        subagent_depth=subagent_depth,
                        already_approved=False,
                    )
                    if outcome.decision == PermissionDecision.ASK:
                        async for ev in self._pause_for_approval(
                            actor=actor,
                            turn=turn,
                            call=outcome.call,
                            reason=outcome.ask_reason,
                            messages=messages,
                            mode=mode,
                            budget=budget,
                            model_override=model_override,
                            subagent_depth=subagent_depth,
                            step=step,
                            tool_calls_used=tool_calls_used + consumed,
                            pending_calls=step_tool_calls[consumed:],
                        ):
                            yield ev
                        yield "__PAUSED__"
                        return
                    yield self._emit_outcome_event(turn, outcome)
                    if outcome.result and outcome.result.ok and isinstance(outcome.result.ui_view.get("ui_card"), dict):
                        yield self._emit(
                            thread_id=turn.thread_id,
                            turn_id=turn.turn_id,
                            event_type=EventType.ITEM_COMPLETED,
                            item_id=f"card_{uuid.uuid4().hex[:10]}",
                            item_type=ItemType.UI_CARD,
                            payload=dict(outcome.result.ui_view["ui_card"]),
                        )
                    messages.append(self._executor.outcome_to_tool_message(outcome))
                    consumed += 1

    def _emit_outcome_event(self, turn: Turn, outcome: ExecutedToolOutcome) -> ItemEvent:
        if outcome.decision == PermissionDecision.DENY:
            return self._emit(
                thread_id=turn.thread_id,
                turn_id=turn.turn_id,
                event_type=EventType.ITEM_COMPLETED,
                item_id=outcome.call.call_id,
                item_type=ItemType.TOOL_CALL,
                payload={
                    "call_id": outcome.call.call_id,
                    "tool": outcome.call.tool_name,
                    "ok": False,
                    "denied": True,
                    "error": outcome.deny_reason,
                },
            )
        assert outcome.result is not None
        res = outcome.result
        return self._emit(
            thread_id=turn.thread_id,
            turn_id=turn.turn_id,
            event_type=EventType.ITEM_COMPLETED,
            item_id=res.call_id,
            item_type=ItemType.TOOL_CALL,
            payload={
                "call_id": res.call_id,
                "tool": res.tool_name,
                "ok": res.ok,
                "error": res.error,
                "duration_ms": res.duration_ms,
                "truncated": res.truncated,
                "spilled_file_id": res.spilled_file_id,
                "has_more": res.has_more,
                "next_offset": res.next_offset,
                "ui_view": res.ui_view,
            },
        )

    async def _pause_for_approval(
        self,
        *,
        actor: ActorScope,
        turn: Turn,
        call: ToolCallRequest,
        reason: str,
        messages: list[dict[str, Any]],
        mode: PermissionMode,
        budget: TurnBudget,
        model_override: str | None,
        subagent_depth: int,
        step: int,
        tool_calls_used: int,
        pending_calls: list[ToolCallRequest],
    ) -> AsyncIterator[ItemEvent]:
        approval = ApprovalRequest(
            approval_id=f"apr_{uuid.uuid4().hex[:14]}",
            thread_id=turn.thread_id,
            turn_id=turn.turn_id,
            call_id=call.call_id,
            tool_name=call.tool_name,
            arguments=call.arguments,
            reason=reason,
        )
        resume_state = {
            "messages": messages,
            "permission_mode": mode.value,
            "budget": budget.model_dump(),
            "model_override": model_override,
            "subagent_depth": subagent_depth,
            "step": step,
            "tool_calls_used": tool_calls_used,
            "pending_calls": [c.model_dump() for c in pending_calls],
        }
        self.store.save_pending_approval(actor, approval, resume_state)
        self.store.record_audit_event(
            actor=actor,
            thread_id=turn.thread_id,
            turn_id=turn.turn_id,
            tool_name=call.tool_name,
            decision=PermissionDecision.ASK.value,
            ok=True,
            duration_ms=0,
            detail={"approval_id": approval.approval_id, "reason": reason},
        )
        turn.status = TurnStatus.AWAITING_APPROVAL
        self.store.update_turn(turn)
        yield self._emit(
            thread_id=turn.thread_id,
            turn_id=turn.turn_id,
            event_type=EventType.APPROVAL_REQUIRED,
            item_id=approval.approval_id,
            item_type=ItemType.APPROVAL_REQUEST,
            payload={
                "approval_id": approval.approval_id,
                "call_id": call.call_id,
                "tool_name": call.tool_name,
                "arguments": call.arguments,
                "reason": reason,
            },
        )

    async def _pause_for_user_input(
        self,
        *,
        actor: ActorScope,
        turn: Turn,
        call: ToolCallRequest,
        messages: list[dict[str, Any]],
        mode: PermissionMode,
        budget: TurnBudget,
        model_override: str | None,
        subagent_depth: int,
        step: int,
        tool_calls_used: int,
        pending_calls: list[ToolCallRequest],
    ) -> AsyncIterator[ItemEvent]:
        raw_questions = call.arguments.get("questions") or []
        questions = [UserInputQuestion.model_validate(q) for q in raw_questions]
        req = UserInputRequest(
            input_id=f"inp_{uuid.uuid4().hex[:14]}",
            thread_id=turn.thread_id,
            turn_id=turn.turn_id,
            call_id=call.call_id,
            owner_key=actor.owner_key,
            questions=questions,
        )
        resume_state = {
            "messages": messages,
            "mode": mode.value,
            "budget": budget.model_dump(),
            "model_override": model_override,
            "subagent_depth": subagent_depth,
            "step": step,
            "tool_calls_used": tool_calls_used,
            "pending_calls": [c.model_dump() for c in pending_calls],
        }
        self.store.create_user_input(req, resume_state=resume_state)
        turn.status = TurnStatus.AWAITING_INPUT
        self.store.update_turn(turn)
        yield self._emit(
            thread_id=turn.thread_id,
            turn_id=turn.turn_id,
            event_type=EventType.INPUT_REQUIRED,
            item_id=req.input_id,
            item_type=ItemType.USER_INPUT,
            payload={
                "input_id": req.input_id,
                "call_id": call.call_id,
                "questions": [q.model_dump(mode="json") for q in req.questions],
            },
        )
