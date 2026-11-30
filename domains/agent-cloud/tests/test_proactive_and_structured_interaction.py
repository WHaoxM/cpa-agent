"""End-to-end verification of Codex-style Structured Interaction (ask_user + emit_card) and Hermes-style Proactive Scheduler / Cron / Heartbeat / Inbox."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from contracts import ActorScope, ExplicitContext, PermissionMode, ToolCallRequest, TurnRequest, TurnStatus
from edge import create_http_app
from runtime import AgentCloudRuntime
from services.model import ScriptedModelProvider, ScriptedResponse
from services.scheduler import compute_next_run


@pytest.mark.asyncio
async def test_ask_user_restart_surviving_pause_resume_secret_masking_and_emit_card(tmp_path: Path) -> None:
    # Phase 1: Agent calls `ask_user` with selectable options + a secret question -> turn pauses in AWAITING_INPUT.
    model1 = ScriptedModelProvider(
        [
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="c_ask",
                        tool_name="ask_user",
                        arguments={
                            "questions": [
                                {
                                    "id": "target_city",
                                    "header": "City",
                                    "question": "Which city are you targeting for your next role?",
                                    "options": [
                                        {"label": "Shanghai", "description": "Strong AI & fintech hub"},
                                        {"label": "Beijing", "description": "Dense LLM & infra teams"},
                                    ],
                                },
                                {
                                    "id": "salary_floor",
                                    "header": "Compensation",
                                    "question": "Minimum acceptable annual package?",
                                    "is_secret": True,
                                },
                            ]
                        },
                    )
                ]
            )
        ]
    )
    rt1 = AgentCloudRuntime.create(data_dir=tmp_path, model=model1, enable_scheduler=False)
    app1 = create_http_app(rt1)
    headers = {"X-Actor-User-Id": "alice", "X-Actor-Tenant-Id": "t1"}

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app1), base_url="http://test") as client:
        t = (await client.post("/v1/threads", headers=headers, json={"title": "Career Setup"})).json()
        turn = (
            await client.post(
                f"/v1/threads/{t['thread_id']}/turns",
                headers=headers,
                json={"message": "Help me plan my job search."},
            )
        ).json()
        assert turn["status"] == "awaiting_input"
        assert turn["pending_input"] is not None
        input_id = turn["pending_input"]["input_id"]
        assert len(turn["pending_input"]["questions"]) == 2

        # Cross-user cannot hijack Alice's pending input
        r_hijack = await client.post(
            f"/v1/turns/{turn['turn_id']}/input",
            headers={"X-Actor-User-Id": "bob", "X-Actor-Tenant-Id": "t1"},
            json={"input_id": input_id, "answers": {"target_city": ["Beijing"]}},
        )
        assert r_hijack.status_code == 404

    await rt1.close()

    # Phase 2: Simulate full process restart -> new AgentCloudRuntime reads SQLite `user_inputs`,
    # resumes the turn, agent emits a structured UI card via `emit_card`, and finishes!
    model2 = ScriptedModelProvider(
        [
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="c_card",
                        tool_name="emit_card",
                        arguments={
                            "card_type": "plan",
                            "title": "Shanghai 2-Week Sprint Plan",
                            "summary": "Focused resume polish + 15 backend/AI applications",
                            "data": {"city": "Shanghai", "weeks": 2},
                            "actions": [{"label": "Confirm Plan", "action": "confirm_plan"}],
                        },
                    )
                ]
            ),
            ScriptedResponse(text_chunks=["Your Shanghai sprint plan is ready!"]),
        ]
    )
    rt2 = AgentCloudRuntime.create(data_dir=tmp_path, model=model2, enable_scheduler=False)
    app2 = create_http_app(rt2)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app2), base_url="http://test") as client:
        resumed = (
            await client.post(
                f"/v1/turns/{turn['turn_id']}/input",
                headers=headers,
                json={
                    "input_id": input_id,
                    "answers": {"target_city": ["Shanghai"], "salary_floor": ["500k RMB"]},
                },
            )
        ).json()
        assert resumed["status"] == "completed"
        assert resumed["pending_input"] is None
        assert "Shanghai sprint plan" in resumed["reply"]
        assert len(resumed["cards"]) == 1
        assert resumed["cards"][0]["card_type"] == "plan"
        assert resumed["cards"][0]["title"] == "Shanghai 2-Week Sprint Plan"

        # Verify secret answer was masked in persisted events while live model saw it
        events = (await client.get(f"/v1/threads/{t['thread_id']}/events", headers=headers)).json()["events"]
        resolved_ev = next(e for e in events if e["event_type"] == "input.resolved")
        assert resolved_ev["payload"]["answers"]["salary_floor"] == ["[redacted-secret]"]
        # Live model received the real answer in its tool message
        tool_msgs = [m for m in model2.recorded_calls[0]["messages"] if m.get("role") == "tool"]
        assert any("500k RMB" in str(m["content"]) for m in tool_msgs)

    await rt2.close()


@pytest.mark.asyncio
async def test_proactive_scheduler_cron_timezone_at_most_once_and_heartbeat_silence(tmp_path: Path) -> None:
    # 1. Verify pinned IANA timezone cron computation (Asia/Shanghai 09:00 == 01:00 UTC)
    base_utc = datetime(2026, 11, 30, 0, 30, tzinfo=timezone.utc)  # 08:30 Asia/Shanghai
    nxt = compute_next_run("cron", "0 9 * * *", tz_name="Asia/Shanghai", after=base_utc)
    assert nxt == datetime(2026, 11, 30, 1, 0, tzinfo=timezone.utc)

    # 2. Agent autonomously schedules a recurring task via `schedule_task` + heartbeat check-in
    model = ScriptedModelProvider(
        [
            # Turn 1: Agent creates a scheduled reminder via tool
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="c_sch",
                        tool_name="schedule_task",
                        arguments={
                            "action": "create",
                            "name": "Daily Study Brief",
                            "schedule_kind": "interval",
                            "schedule_expr": "1h",
                            "prompt": "Summarize today's backend study goals.",
                            "timezone": "Asia/Shanghai",
                        },
                    )
                ]
            ),
            ScriptedResponse(text_chunks=["Done! I scheduled your Daily Study Brief."]),
            # Proactive run 1 (Heartbeat, due at +30m): replies HEARTBEAT_OK -> suppressed from inbox (no spam!)
            ScriptedResponse(text_chunks=["HEARTBEAT_OK"]),
            # Proactive run 2 (Daily Study Brief, due at +1h): emits a card + actionable brief -> delivered to inbox!
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="c_card_pro",
                        tool_name="emit_card",
                        arguments={
                            "card_type": "checklist",
                            "title": "Today's 3 Focus Tasks",
                            "summary": "Review FastAPI async + 2 LeetCode medium + update resume",
                        },
                    )
                ]
            ),
            ScriptedResponse(text_chunks=["Good morning! Here are today's 3 study goals."]),
        ]
    )
    rt = AgentCloudRuntime.create(data_dir=tmp_path, model=model, enable_scheduler=False)
    actor = ActorScope(tenant_id="t1", user_id="alice")
    app = create_http_app(rt)
    headers = {"X-Actor-User-Id": "alice", "X-Actor-Tenant-Id": "t1"}

    # Turn 1: Agent creates job autonomously in AUTO mode
    t1 = rt.store.create_thread(actor, app_id=rt.default_app_id, permission_mode=PermissionMode.AUTO)
    r1 = await rt.harness.run_turn(
        TurnRequest(
            actor=actor,
            thread_id=t1.thread_id,
            explicit_context=ExplicitContext(message="每小时提醒我学习目标"),
        )
    )
    assert r1.status == TurnStatus.COMPLETED

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        jobs = (await client.get("/v1/schedules", headers=headers)).json()["schedules"]
        assert len(jobs) == 1
        study_job_id = jobs[0]["job_id"]

        # Create a heartbeat job via HTTP API
        r_hb = await client.post(
            "/v1/schedules",
            headers=headers,
            json={
                "name": "Career Progress Heartbeat",
                "schedule_kind": "heartbeat",
                "schedule_expr": "30m",
                "prompt": "Check if any urgent deadlines are approaching.",
                "timezone": "Asia/Shanghai",
            },
        )
        assert r_hb.status_code == 200
        hb_job_id = r_hb.json()["job_id"]

        # Advance clock +2 hours -> tick_now fires BOTH due jobs exactly once
        future_now = datetime.now(timezone.utc) + timedelta(hours=2)
        tick1 = await rt.scheduler.tick_now(now=future_now)
        assert len(tick1) == 2

        by_id = {x["job_id"]: x for x in tick1}
        assert by_id[study_job_id]["status"] == "completed"
        assert by_id[study_job_id]["suppressed"] is False
        assert by_id[study_job_id]["inbox_item_id"] is not None

        # Heartbeat returned HEARTBEAT_OK -> suppressed cleanly, zero inbox spam!
        assert by_id[hb_job_id]["status"] == "heartbeat_ok"
        assert by_id[hb_job_id]["suppressed"] is True
        assert by_id[hb_job_id]["inbox_item_id"] is None

        # Immediate second tick at the same timestamp must NOT double-fire (at-most-once!)
        tick2 = await rt.scheduler.tick_now(now=future_now)
        assert tick2 == []

        # Verify inbox contains ONLY the actionable study brief with its UI card, and owner-isolated
        inbox = (await client.get("/v1/inbox", headers=headers)).json()["items"]
        assert len(inbox) == 1
        assert inbox[0]["title"] == "Daily Study Brief"
        assert len(inbox[0]["cards"]) == 1
        assert inbox[0]["read"] is False

        r_mark = await client.post(f"/v1/inbox/{inbox[0]['item_id']}/read", headers=headers)
        assert r_mark.status_code == 200
        unread = (await client.get("/v1/inbox", headers=headers, params={"unread_only": "true"})).json()["items"]
        assert unread == []

        # Bob cannot see Alice's schedules or inbox
        assert (await client.get("/v1/schedules", headers={"X-Actor-User-Id": "bob", "X-Actor-Tenant-Id": "t1"})).json()["schedules"] == []
        assert (await client.get("/v1/inbox", headers={"X-Actor-User-Id": "bob", "X-Actor-Tenant-Id": "t1"})).json()["items"] == []

    await rt.close()
