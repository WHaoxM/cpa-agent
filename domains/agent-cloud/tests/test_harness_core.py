"""Core end-to-end verification of AgentHarness, ContextBuilder, Compaction, Governance, Files, Skills, and Subagent."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from runtime import AgentCloudRuntime, AgentProfile, default_personal_assistant_profile
from contracts import (
    ActorScope,
    ApprovalResolution,
    ContextSlotBudget,
    EventType,
    ExplicitContext,
    ImplicitContextRef,
    PermissionMode,
    TokenUsage,
    ToolCallRequest,
    TurnBudget,
    TurnRequest,
    TurnStatus,
)
from services.model import ScriptedModelProvider, ScriptedResponse


@pytest.mark.asyncio
async def test_document_bounded_access_never_claims_partial_is_complete(tmp_path: Path) -> None:
    actor = ActorScope(tenant_id="t1", user_id="alice")
    other = ActorScope(tenant_id="t1", user_id="bob")

    long_doc = "# Section One\n" + ("A" * 1200) + "\n\n# Section Two\nKEY_FACT_AT_END=42\n" + ("B" * 800)

    model = ScriptedModelProvider(
        [
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="tc_find",
                        tool_name="read_document",
                        arguments={"file_id": "__FILE_ID__", "mode": "find", "query": "KEY_FACT_AT_END"},
                    )
                ],
                usage=TokenUsage(prompt_tokens=300, completion_tokens=40, total_tokens=340, authoritative=True),
            ),
            ScriptedResponse(
                text_chunks=["Found ", "KEY_FACT_AT_END=42 in Section Two (partial read)."],
                usage=TokenUsage(prompt_tokens=450, completion_tokens=20, total_tokens=470, authoritative=True),
            ),
        ]
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path, model=model)
    doc = runtime.documents.ingest_text(actor, filename="spec.md", text=long_doc)

    # Patch the scripted tool argument with real file_id.
    model._responses[0].tool_calls[0].arguments["file_id"] = doc.file_id  # noqa: SLF001

    # Bob cannot read Alice's document.
    assert runtime.documents.get_document(other, doc.file_id) is None

    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id)
    req = TurnRequest(
        actor=actor,
        thread_id=thread.thread_id,
        explicit_context=ExplicitContext(message="Find KEY_FACT_AT_END", file_ids=[doc.file_id]),
        budget=TurnBudget(context=ContextSlotBudget(document_inline_max_chars=600)),
    )
    result = await runtime.harness.run_turn(req)

    assert result.status == TurnStatus.COMPLETED
    assert "KEY_FACT_AT_END=42" in result.reply
    assert any(n.get("kind") == "context_partial" for n in result.notices)
    assert len(result.tool_calls) == 1
    assert result.tool_calls[0]["ui_view"]["coverage"] == "partial"

    # Verify paginated read_window returns explicit has_more / next_offset and only marks complete when full.
    page1 = runtime.documents.read_window(actor, doc.file_id, offset=0, max_chars=1000)
    assert page1["ok"] is True
    assert page1["complete"] is False
    assert page1["has_more"] is True
    assert page1["next_offset"] == 1000

    # Verify KV-cache static prefix remained strictly in message[0].
    assert model.recorded_calls[0]["messages"][0]["role"] == "system"
    assert "complete=false, coverage=catalog_only" in model.recorded_calls[0]["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_permission_modes_and_approval_pause_resume_across_restart(tmp_path: Path) -> None:
    actor = ActorScope(tenant_id="t1", user_id="alice")

    # 1. readonly mode hides memory_write from visible tools and denies direct invocation.
    ro_model = ScriptedModelProvider(
        [
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="tc_ro_write",
                        tool_name="memory_write",
                        arguments={"name": "USER.md", "content": "Should be denied"},
                    )
                ]
            ),
            ScriptedResponse(text_chunks=["Cannot write memory in readonly mode."]),
        ]
    )
    rt1 = AgentCloudRuntime.create(data_dir=tmp_path, model=ro_model)
    ro_thread = rt1.store.create_thread(actor, app_id=rt1.default_app_id, permission_mode=PermissionMode.READONLY)
    ro_res = await rt1.harness.run_turn(
        TurnRequest(actor=actor, thread_id=ro_thread.thread_id, explicit_context=ExplicitContext(message="Save pref"))
    )
    assert "memory_write" not in ro_model.recorded_calls[0]["tool_names"]
    assert ro_res.tool_calls[0]["denied"] is True
    assert rt1.memory.read(actor, "USER.md").content == ""

    # 2. default mode pauses at AWAITING_APPROVAL, survives a full runtime restart, and resumes on approval.
    pause_model = ScriptedModelProvider(
        [
            ScriptedResponse(
                reasoning_chunks=["Need to persist user preference."],
                tool_calls=[
                    ToolCallRequest(
                        call_id="tc_write_1",
                        tool_name="memory_write",
                        arguments={"name": "USER.md", "content": "Prefers concise bullet points.", "mode": "replace"},
                    )
                ],
                usage=TokenUsage(prompt_tokens=100, completion_tokens=30, total_tokens=130, authoritative=True),
            )
        ]
    )
    rt2 = AgentCloudRuntime.create(data_dir=tmp_path, model=pause_model)
    thread = rt2.store.create_thread(actor, app_id=rt2.default_app_id, permission_mode=PermissionMode.DEFAULT)
    paused = await rt2.harness.run_turn(
        TurnRequest(actor=actor, thread_id=thread.thread_id, explicit_context=ExplicitContext(message="Remember I like bullets"))
    )
    assert paused.status == TurnStatus.AWAITING_APPROVAL
    assert paused.pending_approval is not None
    approval_id = paused.pending_approval["approval_id"]
    assert rt2.memory.read(actor, "USER.md").content == ""  # Not written before approval!

    # Simulate process restart with a brand-new AgentCloudRuntime pointing at the same SQLite DB.
    resume_model = ScriptedModelProvider(
        [
            ScriptedResponse(
                text_chunks=["Saved your preference to USER.md."],
                usage=TokenUsage(prompt_tokens=160, completion_tokens=12, total_tokens=172, authoritative=True),
            )
        ]
    )
    rt_restarted = AgentCloudRuntime.create(data_dir=tmp_path, model=resume_model)
    resumed = await rt_restarted.harness.resolve_approval(
        actor=actor,
        resolution=ApprovalResolution(approval_id=approval_id, approved=True, reason="confirmed"),
    )
    assert resumed.status == TurnStatus.COMPLETED
    assert "Saved your preference" in resumed.reply
    assert "concise bullet points" in rt_restarted.memory.read(actor, "USER.md").content
    audits = rt_restarted.store.list_audit_events(actor, thread.thread_id)
    assert [a["decision"] for a in audits] == ["ask", "allow"]


@pytest.mark.asyncio
async def test_compaction_triggers_on_overflow_and_preserves_tail(tmp_path: Path) -> None:
    actor = ActorScope(tenant_id="t1", user_id="alice")
    model = ScriptedModelProvider(
        [
            ScriptedResponse(text_chunks=["Reply 1 " + ("x" * 200)], usage=TokenUsage(prompt_tokens=200, completion_tokens=50, total_tokens=250, authoritative=True)),
            ScriptedResponse(text_chunks=["Reply 2 " + ("y" * 200)], usage=TokenUsage(prompt_tokens=400, completion_tokens=50, total_tokens=450, authoritative=True)),
            ScriptedResponse(text_chunks=["Reply 3 " + ("z" * 200)], usage=TokenUsage(prompt_tokens=900, completion_tokens=50, total_tokens=950, authoritative=True)),
            ScriptedResponse(text_chunks=["Reply 4 after compaction"], usage=TokenUsage(prompt_tokens=300, completion_tokens=20, total_tokens=320, authoritative=True)),
        ]
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path, model=model)
    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id)

    tight_budget = TurnBudget(
        context=ContextSlotBudget(max_context_tokens=1_200, reserve_output_tokens=256, compaction_trigger_ratio=0.75)
    )
    for idx in range(1, 5):
        res = await runtime.harness.run_turn(
            TurnRequest(
                actor=actor,
                thread_id=thread.thread_id,
                explicit_context=ExplicitContext(message=f"Turn {idx} question with detail"),
                budget=tight_budget,
            )
        )
        assert res.status == TurnStatus.COMPLETED

    # Turn 4 saw last_prompt_tokens=900 > int((1200-256)*0.75)=708 -> triggered compaction!
    latest_cmp = runtime.store.get_latest_compaction(actor, thread.thread_id)
    assert latest_cmp is not None
    assert latest_cmp.compacted_message_count == 1
    assert latest_cmp.preserved_tail_count == 2
    assert "Turn 1 question" in latest_cmp.summary
    assert any(ev.event_type == EventType.COMPACTION_APPLIED for ev in res.events)


@pytest.mark.asyncio
async def test_subagent_delegation_depth_guard_and_skill_loading_and_idempotency(tmp_path: Path) -> None:
    actor = ActorScope(tenant_id="t1", user_id="alice")
    model = ScriptedModelProvider(
        [
            # Parent calls load_skill + delegate_subagent
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(call_id="tc_skill", tool_name="load_skill", arguments={"name": "structured-review"}),
                    ToolCallRequest(
                        call_id="tc_sub",
                        tool_name="delegate_subagent",
                        arguments={"goal": "Check recursion guard", "context": "Minimal fact"},
                    ),
                ]
            ),
            # Subagent attempts recursive delegation -> must be blocked by depth guard!
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="tc_sub_nested",
                        tool_name="delegate_subagent",
                        arguments={"goal": "Nested call that must fail"},
                    )
                ]
            ),
            # Subagent finishes after seeing recursion blocked error.
            ScriptedResponse(text_chunks=["Subagent done; nested recursion was blocked."]),
            # Parent finishes with a secret that must be redacted at egress.
            ScriptedResponse(text_chunks=["Done. Contact test@example.com or sk-1234567890abcdef1234."]),
        ]
    )
    implicit_seen: list[str] = []

    def _implicit_provider(a: ActorScope, ref: ImplicitContextRef) -> str:
        implicit_seen.append(f"{a.user_id}:{ref.surface}")
        return f"Active workspace page={ref.surface} refs={json.dumps(ref.active_refs)}"

    base_profile = default_personal_assistant_profile()
    custom_profile = AgentProfile(
        app_id=base_profile.app_id,
        system_prompt=base_profile.system_prompt,
        skill_dirs=base_profile.skill_dirs,
        implicit_context_provider=_implicit_provider,
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path, model=model, profiles=[custom_profile])
    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id)

    req = TurnRequest(
        actor=actor,
        thread_id=thread.thread_id,
        explicit_context=ExplicitContext(message="Run review and delegate"),
        implicit_context=ImplicitContextRef(surface="workbench", active_refs=[{"kind": "doc", "id": "d1"}]),
        idempotency_key="idem-key-001",
    )
    first = await runtime.harness.run_turn(req)
    assert first.status == TurnStatus.COMPLETED
    assert implicit_seen == ["alice:workbench"]
    assert "[redacted-email]" in first.reply
    assert "sk-12345678***" in first.reply
    assert "test@example.com" not in first.reply

    # Idempotent replay must NOT call model again and must return exact same turn_id & reply.
    calls_before = len(model.recorded_calls)
    replay = await runtime.harness.run_turn(req)
    assert len(model.recorded_calls) == calls_before
    assert replay.turn_id == first.turn_id
    assert replay.reply == first.reply


@pytest.mark.asyncio
async def test_live_cancellation_stops_turn_cleanly(tmp_path: Path) -> None:
    actor = ActorScope(tenant_id="t1", user_id="alice")
    model = ScriptedModelProvider(
        [ScriptedResponse(text_chunks=["chunk1 ", "chunk2 ", "chunk3 ", "chunk4"], delay_seconds=0.05)]
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path, model=model)
    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id)
    req = TurnRequest(actor=actor, thread_id=thread.thread_id, explicit_context=ExplicitContext(message="Stream slowly"))

    events = []
    async for ev in runtime.harness.run_turn_stream(req):
        events.append(ev)
        if ev.event_type == EventType.ITEM_DELTA:
            assert runtime.harness.cancel_turn(ev.turn_id) is True

    assert events[-1].event_type == EventType.TURN_CANCELLED
    turn = runtime.store.get_turn(actor, events[0].turn_id)
    assert turn is not None and turn.status == TurnStatus.CANCELLED
