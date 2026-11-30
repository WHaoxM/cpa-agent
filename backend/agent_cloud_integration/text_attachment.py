"""A bounded legacy text projection, exposed through an Agent Cloud native tool."""

from contextvars import ContextVar
from hashlib import sha256
import json

APP_ID = "cpa_text_attachment"
TOOL = "career_mounted_text"
BODY_FIELD = "cpa_mounted_text"
PAGE_CHARS = 768
MAX_CHARS = 3 * PAGE_CHARS
MAX_BYTES = MAX_CHARS * 4
PAGE = ContextVar("cpa_mounted_text", default=None)


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def validate_text(text: object) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
        raise ValueError("invalid mounted text size")
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise ValueError("invalid mounted text byte size")
    return text


def page_coverage(total: int, offset: int) -> dict:
    end = min(total, offset + PAGE_CHARS)
    return {
        "offset": offset, "returned": end - offset, "total": total,
        "has_more": end < total, "next_offset": end if end < total else None,
    }


def install_tool(registry) -> None:
    from contracts import ToolExecutionResult, ToolRiskLevel, ToolSpec

    async def read(ctx, arguments):
        binding = PAGE.get()
        if (set(arguments) - {"offset"} or binding is None
                or (ctx.actor.owner_key, ctx.thread_id) != binding[:2]):
            return ToolExecutionResult(
                call_id="", tool_name=TOOL, ok=False, error="无当前会话的文本资料",
                model_view='{"status":"unavailable"}', ui_view={"status": "unavailable"},
            )
        text = binding[2]
        offset = arguments.get("offset", 0)
        if type(offset) is not int or not 0 <= offset < len(text) or offset % PAGE_CHARS:
            return ToolExecutionResult(
                call_id="", tool_name=TOOL, ok=False, error="请从 0 开始或使用上页 next_offset。",
                model_view='{"status":"invalid_offset"}', ui_view={"status": "invalid_offset"},
            )
        coverage = page_coverage(len(text), offset)
        receipt = {"status": "read", "sha256": digest(text), "coverage": coverage}
        return ToolExecutionResult(
            call_id="", tool_name=TOOL, ok=True,
            model_view=json.dumps({"text": text[offset:offset + PAGE_CHARS], "coverage": coverage},
                                  ensure_ascii=False),
            ui_view=receipt, has_more=coverage["has_more"], next_offset=coverage["next_offset"],
        )

    registry.register(ToolSpec(
        name=TOOL, description="分页读取本轮已授权的文本。从 0 开始，有 next_offset 时继续读。",
        input_schema={
            "type": "object", "additionalProperties": False,
            "properties": {"offset": {"type": "integer", "minimum": 0, "default": 0}},
        },
        risk_level=ToolRiskLevel.READ_ONLY, source="app",
    ), read)
