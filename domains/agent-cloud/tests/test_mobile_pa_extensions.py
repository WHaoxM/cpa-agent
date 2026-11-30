"""Tests for mobile PA runtime extensions: InboxRanker, AsyncClip, and EvidenceCardGuard."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from contracts import ActorScope, ExplicitContext, PermissionMode, ToolCallRequest, TurnRequest
from edge.http_api import create_http_app
from runtime import AgentCloudRuntime
from services.model.provider import ScriptedModelProvider, ScriptedResponse


@pytest.mark.asyncio
async def test_inbox_feedback_mute_cooldown_and_ranked_today_cap(tmp_path: Path) -> None:
    rt = AgentCloudRuntime.create(
        data_dir=tmp_path / "data",
        model=ScriptedModelProvider([ScriptedResponse(text_chunks=["ok"])]),
        enable_scheduler=False,
    )
    app = create_http_app(rt)
    actor = ActorScope(tenant_id="t1", user_id="u1")
    headers = {"X-Actor-Tenant-Id": "t1", "X-Actor-User-Id": "u1"}

    # Seed 4 inbox items across 3 topics
    i1 = rt.schedules.add_inbox_item(
        owner_key=actor.owner_key, job_id="j1", job_name="n1", thread_id="th1", turn_id="tu1",
        title="暑期实习截止提醒", content="某大厂下周截止", topic_tag="deadline",
    )
    i2 = rt.schedules.add_inbox_item(
        owner_key=actor.owner_key, job_id="j2", job_name="n2", thread_id="th1", turn_id="tu2",
        title="泛泛行业早报", content="一般动态", topic_tag="noise",
    )
    rt.schedules.add_inbox_item(
        owner_key=actor.owner_key, job_id="j3", job_name="n3", thread_id="th1", turn_id="tu3",
        title="AI Agent 项目推荐", content="可两周跑通", topic_tag="projects",
    )
    rt.schedules.add_inbox_item(
        owner_key=actor.owner_key, job_id="j4", job_name="n4", thread_id="th1", turn_id="tu4",
        title="第二条 noise", content="还是 noise", topic_tag="noise",
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Mute 'noise' topic -> should suppress remaining unread 'noise' cards
        fb = await client.post(
            f"/v1/inbox/{i2.item_id}/feedback",
            json={"action": "mute", "note": "不要再推泛泛早报"},
            headers=headers,
        )
        assert fb.status_code == 200
        assert fb.json()["topic_preference"]["muted_until"] is not None

        # Mark 'deadline' useful -> raises weight
        fb2 = await client.post(
            f"/v1/inbox/{i1.item_id}/feedback",
            json={"action": "too_shallow"},
            headers=headers,
        )
        assert fb2.status_code == 200
        assert fb2.json()["topic_preference"]["depth_level"] == 2

        ranked = await client.get("/v1/inbox/ranked", params={"limit": 3, "unread_only": True}, headers=headers)
        assert ranked.status_code == 200
        items = ranked.json()["items"]
        assert all(it["topic_tag"] != "noise" for it in items)
        assert len(items) == 1  # only unread 'projects' remains after i1/i2 feedback + noise mute

    await rt.close()


@pytest.mark.asyncio
async def test_async_clip_digests_into_wiki_and_inbox(tmp_path: Path) -> None:
    rt = AgentCloudRuntime.create(
        data_dir=tmp_path / "data",
        model=ScriptedModelProvider([ScriptedResponse(text_chunks=["ok"])]),
        enable_scheduler=False,
    )
    app = create_http_app(rt)
    actor = ActorScope(tenant_id="t1", user_id="u2")
    headers = {"X-Actor-Tenant-Id": "t1", "X-Actor-User-Id": "u2"}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/v1/inbox/clip",
            json={
                "title": "杭州大模型后端 JD 收藏",
                "source_url": "https://example.com/jd/hz-llm",
                "raw_text": "杭州 30k-45k 要求 Python, FastAPI, LangGraph, RAG 实战经验。",
                "topic_tag": "job_clip",
            },
            headers=headers,
        )
        assert resp.status_code == 200
        clip_id = resp.json()["clip_id"]

        # Drain background digestion task
        assert rt.async_clip is not None
        await rt.async_clip.drain()

        clips = await client.get("/v1/inbox/clips", headers=headers)
        assert clips.status_code == 200
        found = next(c for c in clips.json()["items"] if c["clip_id"] == clip_id)
        assert found["status"] == "completed"
        assert found["parse_status"] == "complete"
        assert found["wiki_slug"].startswith("clips/")

        # Wiki page and inbox card both persisted
        pages = rt.wiki.list_pages(actor)
        assert any(p.domain == "clips" for p in pages)
        inbox = rt.schedules.list_inbox(actor)
        assert len(inbox) == 1
        assert inbox[0].cards[0]["data"]["evidence_status"] == "verified"

    await rt.close()


@pytest.mark.asyncio
async def test_evidence_card_guard_enforces_three_layer_fields_without_modifying_kernel(tmp_path: Path) -> None:
    model = ScriptedModelProvider(
        [
            ScriptedResponse(
                tool_calls=[
                    ToolCallRequest(
                        call_id="c_card",
                        tool_name="emit_card",
                        arguments={
                            "card_type": "career_brief",
                            "title": "北京大模型岗位摘要",
                            "summary": "当前样本偏少，建议先补充投递数据。",
                            "data": {},
                        },
                    )
                ]
            ),
            ScriptedResponse(text_chunks=["已为你生成卡片。"]),
        ]
    )
    rt = AgentCloudRuntime.create(
        data_dir=tmp_path / "data",
        model=model,
        enable_scheduler=False,
    )
    actor = ActorScope(tenant_id="t1", user_id="u3")
    thread = rt.store.create_thread(actor, app_id=rt.default_app_id, title="card-test")
    turn = await rt.harness.run_turn(
        TurnRequest(
            actor=actor,
            thread_id=thread.thread_id,
            app_id=thread.app_id,
            explicit_context=ExplicitContext(message="给我看北京行情"),
            permission_mode=PermissionMode.AUTO,
        )
    )
    assert len(turn.cards) == 1
    card_data = turn.cards[0]["data"]
    assert card_data["evidence_status"] == "insufficient"
    assert card_data["evidence_refs"] == []
    assert "当前样本偏少" in card_data["conclusion"]
    await rt.close()
