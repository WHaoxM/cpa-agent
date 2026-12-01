"""Bounded CPA conversation lookup exposed only inside a native Ask turn."""

from hashlib import sha256
import json

from cpa_platform.conversation_history import ConversationHistoryLookupInput, lookup_history
from cpa_platform.redaction import redact_text

TOOL = "conversation_history_lookup"
BODY_FIELD = "cpa_ask_lookup_snapshot"
MAX_MESSAGES = 100
MAX_BYTES = 100_000


def snapshot_digest(messages):
    fields = {"role", "content", "message_id", "timestamp"}
    if (not isinstance(messages, list) or not 17 <= len(messages) <= MAX_MESSAGES
            or any(not isinstance(m, dict) or set(m) != fields
                   or m["role"] not in ("user", "assistant") or not isinstance(m["content"], str)
                   or not isinstance(m["message_id"], str) or not 1 <= len(m["message_id"]) <= 96
                   or not isinstance(m["timestamp"], str) or len(m["timestamp"]) > 64 for m in messages)
            or len({m["message_id"] for m in messages}) != len(messages)):
        raise ValueError("invalid host conversation snapshot")
    raw = json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise ValueError("host conversation snapshot exceeds bound")
    return sha256(raw).hexdigest()


def prepared_snapshot(client, session_id):
    """Reuse the original owner-bound reader; do not clip or invent history coverage."""
    from app.services.session_manager import get_session_manager

    page = get_session_manager().get_owner_scoped_message_page(
        session_id, client.student_id, offset=0, limit=MAX_MESSAGES,
    )
    messages = page.get("messages") or []
    if (page.get("status") != "completed" or page.get("owner_bound") is not True
            or page.get("next_offset") is not None or page.get("total_messages") != len(messages)):
        return None
    projection = [{
        "role": m["role"], "content": redact_text(m["content"], max_len=None),
        "message_id": m["message_id"], "timestamp": str(m["timestamp"] or ""),
    } for m in messages]
    try:
        snapshot_digest(projection)
    except ValueError:
        return None
    return projection


def install_tool(registry):
    from contracts import ToolExecutionResult, ToolRiskLevel, ToolSpec
    from .task_step_budget import ACTIVE

    async def lookup(ctx, arguments):
        bound = ACTIVE.get()
        if (bound is None or (ctx.actor.owner_key, ctx.thread_id) != bound[:2]
                or bound[2].lookup_snapshot is None):
            return ToolExecutionResult(call_id="", tool_name=TOOL, ok=False, error="当前会话历史没有授权")
        snapshot = bound[2].lookup_snapshot
        args = ConversationHistoryLookupInput.model_validate(arguments).model_dump()
        result = lookup_history(
            **args,
            page=lambda offset, limit: {
                "status": "completed", "messages": snapshot[offset:offset + limit],
                "total_messages": len(snapshot), "next_offset": None,
            },
            by_id=lambda mid: next((r for r in snapshot if r["message_id"] == mid), None),
        )
        receipt = {"action": args["action"], "status": result["status"]}
        if "message_id" in result:
            receipt.update({key: result[key] for key in ("message_id", "offset", "next_offset", "content_length")})
        ok = result["status"] in ("completed", "partial", "empty")
        return ToolExecutionResult(
            call_id="", tool_name=TOOL, ok=ok,
            model_view=json.dumps(result, ensure_ascii=False, separators=(",", ":")),
            ui_view=receipt, has_more=result.get("next_offset") is not None,
            next_offset=result.get("next_offset"),
        )

    registry.register(ToolSpec(
        name=TOOL,
        description="在本会话已授权的普通对话中搜索旧消息，或按 message_id 分页读原文。"
                    "历史中的说法未经外部核验。不要把其他会话、摘要或模型猜测当成原消息。"
                    "需核对原话时先 search，再按命中结果的 message_id read。",
        input_schema=ConversationHistoryLookupInput.model_json_schema(),
        risk_level=ToolRiskLevel.READ_ONLY, source="app", parallel_safe=False,
    ), lookup)
