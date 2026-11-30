"""End-to-end HTTP + true SSE streaming + owner isolation + REAL stdio MCP server integration tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

from runtime import AgentCloudRuntime, AgentProfile, default_personal_assistant_profile
from contracts import PermissionMode, TokenUsage, ToolCallRequest, ToolRiskLevel
from edge import create_http_app
from services.model import ScriptedModelProvider, ScriptedResponse
from services.tools import MCPServerConfig

FAKE_MCP_SERVER = Path(__file__).resolve().parent / "fake_mcp_server.py"


@pytest.mark.asyncio
async def test_http_auth_owner_isolation_and_true_sse_stream_and_replay(tmp_path: Path) -> None:
    model = ScriptedModelProvider(
        [
            ScriptedResponse(
                reasoning_chunks=["Thinking step."],
                text_chunks=["Hello ", "from ", "SSE!"],
                usage=TokenUsage(prompt_tokens=50, completion_tokens=10, total_tokens=60, authoritative=True),
            )
        ]
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path, model=model)
    app = create_http_app(runtime, allow_dev_default_actor=False)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Health works without actor; protected routes fail closed with 401.
        assert (await client.get("/health")).status_code == 200
        assert (await client.post("/v1/threads", json={})).status_code == 401

        alice_headers = {"X-Actor-User-Id": "alice", "X-Actor-Tenant-Id": "org1"}
        bob_headers = {"X-Actor-User-Id": "bob", "X-Actor-Tenant-Id": "org1"}

        created = await client.post("/v1/threads", json={"title": "Demo"}, headers=alice_headers)
        assert created.status_code == 200
        thread_id = created.json()["thread_id"]

        # Bob cannot view Alice's thread.
        assert (await client.get(f"/v1/threads/{thread_id}", headers=bob_headers)).status_code == 404

        # Stream a turn via SSE.
        sse_events: list[tuple[str, dict]] = []
        async with client.stream(
            "POST",
            f"/v1/threads/{thread_id}/turns/stream",
            json={"message": "Say hi"},
            headers=alice_headers,
        ) as resp:
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            current_event = ""
            async for line in resp.aiter_lines():
                if line.startswith("event: "):
                    current_event = line[len("event: ") :].strip()
                elif line.startswith("data: "):
                    sse_events.append((current_event, json.loads(line[len("data: ") :])))

        event_types = [et for et, _ in sse_events]
        assert event_types[0] == "turn.started"
        assert event_types.count("item.delta") == 4  # 1 reasoning + 3 message chunks
        assert event_types[-1] == "turn.completed"

        # Replay events from cursor seq=2.
        replay = await client.get(f"/v1/threads/{thread_id}/events", params={"after_seq": 2}, headers=alice_headers)
        assert replay.status_code == 200
        replayed = replay.json()["events"]
        assert all(ev["seq"] > 2 for ev in replayed)
        assert len(replayed) == len(sse_events) - 2


@pytest.mark.asyncio
async def test_live_stdio_mcp_server_end_to_end_through_http_and_approval(tmp_path: Path) -> None:
    """Spawns a REAL MCP stdio server subprocess, discovers its tools, enforces approval, and executes tool call."""
    model = ScriptedModelProvider(
        [
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="tc_mcp_1",
                        tool_name="mcp__calc__add_numbers",
                        arguments={"a": 19, "b": 23},
                    )
                ]
            ),
            ScriptedResponse(text_chunks=["The MCP calculator returned sum=42."]),
        ]
    )
    base_profile = default_personal_assistant_profile()
    mcp_profile = AgentProfile(
        app_id=base_profile.app_id,
        system_prompt=base_profile.system_prompt,
        skill_dirs=base_profile.skill_dirs,
        mcp_servers=[
            MCPServerConfig(
                name="calc",
                command=sys.executable,
                args=[str(FAKE_MCP_SERVER)],
                risk_level=ToolRiskLevel.EXTERNAL,
            )
        ],
    )
    runtime = AgentCloudRuntime.create(data_dir=tmp_path, model=model, profiles=[mcp_profile])
    await runtime.start()
    try:
        # Verify real MCP tools AND resources were discovered and registered.
        tool_names = {t.name for t in runtime.tools.list_specs()}
        assert "mcp__calc__add_numbers" in tool_names
        assert "mcp__calc__echo_note" in tool_names
        assert "mcp__calc__list_resources" in tool_names
        assert "mcp__calc__read_resource" in tool_names

        app = create_http_app(runtime)
        transport = httpx.ASGITransport(app=app)
        headers = {"X-Actor-User-Id": "alice"}

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            thr = (await client.post("/v1/threads", json={"permission_mode": PermissionMode.DEFAULT.value}, headers=headers)).json()
            thread_id = thr["thread_id"]

            # External MCP tool pauses for approval in default mode.
            paused = (
                await client.post(
                    f"/v1/threads/{thread_id}/turns",
                    json={"message": "Add 19 and 23 via MCP"},
                    headers=headers,
                )
            ).json()
            assert paused["status"] == "awaiting_approval"
            approval_id = paused["pending_approval"]["approval_id"]
            turn_id = paused["turn_id"]

            # Approve via HTTP -> executes REAL MCP subprocess tool -> returns sum=42.
            resumed = (
                await client.post(
                    f"/v1/turns/{turn_id}/approval",
                    json={"approval_id": approval_id, "approved": True},
                    headers=headers,
                )
            ).json()
            assert resumed["status"] == "completed"
            assert "sum=42" in resumed["reply"]
            assert resumed["tool_calls"][0]["ui_view"]["source"] == "mcp"
            assert resumed["tool_calls"][0]["ui_view"]["preview"] == "sum=42"
    finally:
        await runtime.close()
