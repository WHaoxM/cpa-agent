"""End-to-end verification of Codex / DeepSeek Harness / Claude Code production upgrades:

1. Parallel read-only tool batching vs exclusive mutating execution (timing proof)
2. Head+Tail truncation + automatic spill-to-DocumentService behind pointer
3. Per-tool timeout enforcement (DSH timeout-policy)
4. 3-stage compaction: tool-result pruner + pairing balance + LLM summary + Codex #54584 empty-summary guard + manual /compact
5. Repeat-tool doom-loop guard (DSH repeat-tool-reminder)
6. Plugin waterfall hooks + goal-mode `turn_stopping` hook
7. TodoPlugin persistence & KV-cache-safe dynamic injection + WorkspacePlugin sandbox anti-traversal
8. Ephemeral session-scoped approval (works in-process, NEVER survives restart)
9. Live MCP on-demand `load_tools` + live MCP Resources (`list_resources` / `read_resource`) + YAML config loader
10. RetryingModelProvider exponential backoff on transient 429 errors
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from contracts import (
    ActorScope,
    ApprovalResolution,
    ExplicitContext,
    HookRegistrar,
    PermissionMode,
    TokenUsage,
    ToolCallRequest,
    ToolExecutionResult,
    ToolRiskLevel,
    ToolSpec,
    TurnBudget,
    TurnRequest,
    TurnStatus,
    TurnStoppingContext,
)
from edge import create_http_app
from kernel import is_tool_pairing_balanced, prune_stale_tool_results
from runtime import AgentCloudRuntime
from services.model import ModelChunk, RetryingModelProvider, RetryPolicy, ScriptedModelProvider, ScriptedResponse
from services.tools import MCPServerConfig, ToolContext, load_mcp_configs_from_file

FAKE_MCP_SERVER = Path(__file__).resolve().parent / "fake_mcp_server.py"


@pytest.mark.asyncio
async def test_parallel_read_only_tools_and_timeout_and_spill_head_tail(tmp_path: Path) -> None:
    actor = ActorScope(tenant_id="t1", user_id="alice")
    model = ScriptedModelProvider(
        [
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(call_id="c1", tool_name="slow_read", arguments={"tag": "one"}),
                    ToolCallRequest(call_id="c2", tool_name="slow_read", arguments={"tag": "two"}),
                    ToolCallRequest(call_id="c3", tool_name="slow_read", arguments={"tag": "three"}),
                ]
            ),
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(call_id="c_big", tool_name="huge_output", arguments={}),
                    ToolCallRequest(call_id="c_to", tool_name="hung_tool", arguments={}),
                ]
            ),
            ScriptedResponse(text_chunks=["All parallel, spill, and timeout checks verified."]),
        ]
    )
    runtime = AgentCloudRuntime.create(
        data_dir=tmp_path,
        model=model,
        max_tool_output_tokens=200,
        max_tool_output_bytes=700,
    )

    active = 0
    max_concurrent = 0

    async def _slow_read(ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        nonlocal active, max_concurrent
        del ctx
        active += 1
        max_concurrent = max(max_concurrent, active)
        try:
            await asyncio.sleep(0.08)
        finally:
            active -= 1
        tag = args["tag"]
        return ToolExecutionResult(call_id="", tool_name="slow_read", model_view=f"read:{tag}", ui_view={"tag": tag})

    async def _huge_output(ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        del ctx, args
        body = "HEAD_MARKER_123\n" + ("MIDDLE_LINE\n" * 400) + "TAIL_MARKER_999"
        return ToolExecutionResult(call_id="", tool_name="huge_output", model_view=body, ui_view={"size": len(body)})

    async def _hung_tool(ctx: ToolContext, args: dict[str, Any]) -> ToolExecutionResult:
        del ctx, args
        await asyncio.sleep(5.0)
        return ToolExecutionResult(call_id="", tool_name="hung_tool", model_view="never")

    runtime.tools.register(
        ToolSpec(name="slow_read", description="Sleepy read tool", risk_level=ToolRiskLevel.READ_ONLY),
        _slow_read,
    )
    runtime.tools.register(
        ToolSpec(name="huge_output", description="Returns oversized output", risk_level=ToolRiskLevel.READ_ONLY),
        _huge_output,
    )
    runtime.tools.register(
        ToolSpec(
            name="hung_tool",
            description="Exceeds timeout",
            risk_level=ToolRiskLevel.READ_ONLY,
            timeout_seconds=0.1,
        ),
        _hung_tool,
    )

    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id)
    res = await runtime.harness.run_turn(
        TurnRequest(actor=actor, thread_id=thread.thread_id, explicit_context=ExplicitContext(message="Go"))
    )

    assert res.status == TurnStatus.COMPLETED
    assert max_concurrent == 3, f"Expected all 3 read-only tools to overlap concurrently, got max_concurrent={max_concurrent}"

    # Verify huge_output spilled to DocumentService with BOTH head and tail preserved!
    big_card = next(tc for tc in res.tool_calls if tc["tool"] == "huge_output")
    assert big_card["truncated"] is True
    spill_id = big_card["spilled_file_id"]
    assert spill_id is not None
    stored_doc = runtime.documents.get_document(actor, spill_id)
    assert stored_doc is not None and "TAIL_MARKER_999" in stored_doc[1]

    # Verify model received HEAD + middle-elided pointer + TAIL!
    tool_msgs = [m for m in model.recorded_calls[-1]["messages"] if m.get("role") == "tool" and m.get("tool_call_id") == "c_big"]
    assert "HEAD_MARKER_123" in tool_msgs[0]["content"]
    assert "TAIL_MARKER_999" in tool_msgs[0]["content"]
    assert spill_id in tool_msgs[0]["content"]

    # Verify timeout policy returned structured timeout error cleanly.
    to_card = next(tc for tc in res.tool_calls if tc["tool"] == "hung_tool")
    assert to_card["ok"] is False
    assert "timed out" in str(to_card["error"]).lower()


@pytest.mark.asyncio
async def test_three_stage_compaction_pruner_pairing_llm_and_empty_guard(tmp_path: Path) -> None:
    # 1. Tool pairing balance check (DSH toolPairingBalancedBefore).
    msgs = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "x", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "A" * 2000},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "x", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c2", "content": "B" * 2000},
        {"role": "assistant", "content": None, "tool_calls": [{"id": "c3", "type": "function", "function": {"name": "x", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c3", "content": "C" * 2000},
    ]
    assert is_tool_pairing_balanced(msgs, 2) is False  # Cuts between assistant tool_call c1 and tool result c1!
    assert is_tool_pairing_balanced(msgs, 3) is True

    # 2. Tool-result pruner shrinks older bulky tool outputs while keeping latest 2 intact.
    report = prune_stale_tool_results(msgs, keep_recent_tool_messages=2, min_chars_to_prune=1000)
    assert report.pruned_count == 1
    assert report.chars_removed > 1000
    assert "pruned stale tool output" in msgs[2]["content"]
    assert len(msgs[4]["content"]) == 2000
    assert len(msgs[6]["content"]) == 2000

    # 3. LLM compaction validates non-empty text (Codex #54584 reasoning-only reply falls back cleanly!).
    actor = ActorScope(tenant_id="t1", user_id="alice")
    model = ScriptedModelProvider(
        [
            ScriptedResponse(text_chunks=["First answer"]),
            ScriptedResponse(text_chunks=["Second answer"]),
            # Reasoning-only compaction response -> MUST NOT install empty summary; must fall back!
            ScriptedResponse(reasoning_chunks=["Just thinking, no assistant text."], text_chunks=[]),
            # Valid LLM compaction response
            ScriptedResponse(text_chunks=["SNAPSHOT: User completed steps 1-2."]),
        ]
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path, model=model, use_llm_compaction=True)
    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id)
    await runtime.harness.run_turn(TurnRequest(actor=actor, thread_id=thread.thread_id, explicit_context=ExplicitContext(message="Step 1")))
    await runtime.harness.run_turn(TurnRequest(actor=actor, thread_id=thread.thread_id, explicit_context=ExplicitContext(message="Step 2")))

    rec_fallback = await runtime.harness.compact_thread_now(actor, thread.thread_id, preserve_tail_turns=1, use_llm=True)
    assert rec_fallback is not None
    assert rec_fallback.trigger_reason.startswith("deterministic_fallback:")
    assert "Step 1" in rec_fallback.summary

    rec_llm = await runtime.harness.compact_thread_now(actor, thread.thread_id, preserve_tail_turns=1, use_llm=True)
    assert rec_llm is not None
    assert rec_llm.trigger_reason.startswith("llm:")
    assert "SNAPSHOT: User completed steps 1-2." in rec_llm.summary


@pytest.mark.asyncio
async def test_repeat_tool_guard_and_goal_mode_turn_stopping_hook(tmp_path: Path) -> None:
    actor = ActorScope(tenant_id="t1", user_id="alice")
    model = ScriptedModelProvider(
        [
            # Repeat identical tool call 3 times -> triggers RepeatToolGuard reminder!
            ScriptedResponse(tool_calls=[ToolCallRequest(call_id="r1", tool_name="memory_read", arguments={"name": "USER.md"})]),
            ScriptedResponse(tool_calls=[ToolCallRequest(call_id="r2", tool_name="memory_read", arguments={"name": "USER.md"})]),
            ScriptedResponse(tool_calls=[ToolCallRequest(call_id="r3", tool_name="memory_read", arguments={"name": "USER.md"})]),
            # First draft misses required marker -> goal-mode turn_stopping hook sends it back!
            ScriptedResponse(text_chunks=["Draft without checklist."]),
            # Second draft passes goal-mode verifier silently.
            ScriptedResponse(text_chunks=["Final verified answer [VERIFIED]."]),
        ]
    )

    class _GoalVerifierPlugin:
        @property
        def name(self) -> str:
            return "test.goal_verifier"

        def setup(self, host: HookRegistrar) -> None:
            def _check(ctx: TurnStoppingContext) -> str | None:
                if "[VERIFIED]" not in ctx.reply:
                    return "Include [VERIFIED] after confirming your result."
                return None

            host.on_turn_stopping(_check)

    runtime = AgentCloudRuntime.create(data_dir=tmp_path, model=model, plugins=[_GoalVerifierPlugin()])
    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id)
    res = await runtime.harness.run_turn(
        TurnRequest(actor=actor, thread_id=thread.thread_id, explicit_context=ExplicitContext(message="Check memory"))
    )

    assert res.status == TurnStatus.COMPLETED
    assert "[VERIFIED]" in res.reply
    assert res.tool_calls[2]["ui_view"]["repeat_guard"] == "reminder"
    assert any(n.get("kind") == "turn_stopping_continue" for n in res.notices)


@pytest.mark.asyncio
async def test_todo_plugin_workspace_sandbox_and_ephemeral_session_approval(tmp_path: Path) -> None:
    actor = ActorScope(tenant_id="t1", user_id="alice")
    ws_dir = tmp_path / "sandbox_ws"
    ws_dir.mkdir()
    (ws_dir / "hello.txt").write_text("line1\nTARGET_TOKEN=777\nline3\n", encoding="utf-8")

    model = ScriptedModelProvider(
        [
            # Step 1: write todo + grep workspace + try path traversal (blocked!)
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="t_todo",
                        tool_name="todo_write",
                        arguments={"todos": [{"id": "1", "content": "Inspect workspace", "status": "in_progress", "priority": "high"}]},
                    ),
                    ToolCallRequest(call_id="t_grep", tool_name="workspace_grep", arguments={"pattern": "TARGET_TOKEN"}),
                    ToolCallRequest(call_id="t_esc", tool_name="workspace_read", arguments={"path": "../../etc/passwd"}),
                ]
            ),
            # Step 2: mutate workspace file -> pauses for approval
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(call_id="t_w1", tool_name="workspace_write", arguments={"path": "out1.txt", "content": "v1"})
                ]
            ),
            # Step 3: after session-scoped approval, second write succeeds WITHOUT asking again!
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(call_id="t_w2", tool_name="workspace_write", arguments={"path": "out2.txt", "content": "v2"})
                ]
            ),
            ScriptedResponse(text_chunks=["Both files written under session grant."]),
        ]
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path / "data", model=model, workspace_root=ws_dir)
    thread = runtime.store.create_thread(actor, app_id=runtime.default_app_id, permission_mode=PermissionMode.DEFAULT)

    paused = await runtime.harness.run_turn(
        TurnRequest(actor=actor, thread_id=thread.thread_id, explicit_context=ExplicitContext(message="Work in sandbox"))
    )
    assert paused.status == TurnStatus.AWAITING_APPROVAL
    assert paused.pending_approval is not None
    # Verify path traversal was blocked cleanly!
    esc_card = next(tc for tc in paused.tool_calls if tc["call_id"] == "t_esc")
    assert esc_card["ok"] is False and "traversal" in str(esc_card["error"]).lower()
    # Verify todo persisted and injected into step 2 dynamic system message while keeping message[0] static!
    assert len(runtime.store.get_todos(actor, thread.thread_id)) == 1
    assert "## Active Thread Todo Plan" in model.recorded_calls[1]["messages"][1]["content"]
    assert "## Active Thread Todo Plan" not in model.recorded_calls[1]["messages"][0]["content"]

    # Approve with scope='session' -> out1.txt AND out2.txt both succeed without a second prompt!
    resumed = await runtime.harness.resolve_approval(
        actor=actor,
        resolution=ApprovalResolution(approval_id=paused.pending_approval["approval_id"], approved=True, scope="session"),
    )
    assert resumed.status == TurnStatus.COMPLETED
    assert (ws_dir / "out1.txt").read_text(encoding="utf-8") == "v1"
    assert (ws_dir / "out2.txt").read_text(encoding="utf-8") == "v2"

    # Security invariant (Claude Code conversationRecovery.ts): fresh runtime after restart does NOT inherit session grants!
    rt_restarted = AgentCloudRuntime.create(data_dir=tmp_path / "data", model=model, workspace_root=ws_dir)
    assert rt_restarted.governance.has_session_approval(actor, thread.thread_id, "workspace_write") is False


@pytest.mark.asyncio
async def test_mcp_on_demand_loading_resources_and_yaml_config(tmp_path: Path) -> None:
    cfg_file = tmp_path / "mcp.yaml"
    cfg_file.write_text(
        f"""
servers:
  - name: calc
    transport: stdio
    command: "{sys.executable}"
    args: ["{FAKE_MCP_SERVER.as_posix()}"]
    risk_level: read_only
    tool_loading: on-demand
    expose_resources: true
""",
        encoding="utf-8",
    )
    loaded_cfgs = load_mcp_configs_from_file(cfg_file)
    assert len(loaded_cfgs) == 1 and loaded_cfgs[0].tool_loading == "on-demand"

    model = ScriptedModelProvider(
        [
            # Step 1: only load_tools + resource tools are visible initially; model calls load_tools & read_resource!
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(call_id="m_load", tool_name="mcp__calc__load_tools", arguments={"tool_names": ["add_numbers"]}),
                    ToolCallRequest(call_id="m_res", tool_name="mcp__calc__read_resource", arguments={"uri": "note://welcome"}),
                ]
            ),
            # Step 2: now mcp__calc__add_numbers IS dynamically visible and callable!
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(call_id="m_add", tool_name="mcp__calc__add_numbers", arguments={"a": 7, "b": 8})
                ]
            ),
            ScriptedResponse(text_chunks=["Loaded on-demand MCP tool (sum=15) and read MCP resource."]),
        ]
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path / "data", model=model, mcp_config_path=cfg_file)
    await runtime.start()
    try:
        # Before turn: add_numbers must NOT bloat initial tool list!
        assert "mcp__calc__add_numbers" not in {t.name for t in runtime.tools.list_specs()}
        assert "mcp__calc__load_tools" in {t.name for t in runtime.tools.list_specs()}

        app = create_http_app(runtime)
        transport = httpx.ASGITransport(app=app)
        headers = {"X-Actor-User-Id": "alice"}
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            thr = (await client.post("/v1/threads", json={}, headers=headers)).json()
            res = (
                await client.post(
                    f"/v1/threads/{thr['thread_id']}/turns",
                    json={"message": "Use MCP on-demand tool and resource"},
                    headers=headers,
                )
            ).json()
            assert res["status"] == "completed"
            assert "sum=15" in res["reply"]
            # Step 1 did NOT see add_numbers; Step 2 DID see add_numbers!
            assert "mcp__calc__add_numbers" not in model.recorded_calls[0]["tool_names"]
            assert "mcp__calc__add_numbers" in model.recorded_calls[1]["tool_names"]
            # Verify MCP resource content came from live server
            res_msg = [m for m in model.recorded_calls[1]["messages"] if m.get("tool_call_id") == "m_res"][0]
            assert "MCP_RESOURCE_OK" in res_msg["content"]
    finally:
        await runtime.close()


@pytest.mark.asyncio
async def test_retrying_model_provider_recovers_from_transient_429() -> None:
    class _FlakyProvider:
        def __init__(self) -> None:
            self.attempts = 0

        @property
        def default_model(self) -> str:
            return "flaky-model"

        async def stream_chat(self, *, messages, tools, model=None, max_tokens=None):
            del messages, tools, model, max_tokens
            self.attempts += 1
            if self.attempts < 2:
                err = RuntimeError("rate limited")
                err.status_code = 429  # type: ignore[attr-defined]
                raise err
            yield ModelChunk(kind="text_delta", text="recovered")
            yield ModelChunk(kind="done", finish_reason="stop")

    flaky = _FlakyProvider()
    wrapped = RetryingModelProvider(flaky, policy=RetryPolicy(max_attempts=3, initial_delay_seconds=0.01))
    chunks = [c async for c in wrapped.stream_chat(messages=[], tools=[])]
    assert flaky.attempts == 2
    assert chunks[0].text == "recovered"
