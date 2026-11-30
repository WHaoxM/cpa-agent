"""A bounded legacy text projection, exposed through an Agent Cloud native tool."""

from base64 import b64decode, urlsafe_b64encode
from binascii import Error
from contextvars import ContextVar
from hashlib import sha256
import json

APP_ID = "cpa_text_attachment"
TOOL = "career_mounted_text"
HEADER = b"x-cpa-mounted-text"
MAX_CHARS = 768
MAX_BYTES = MAX_CHARS * 4
PAGE = ContextVar("cpa_mounted_text", default=None)


def digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def encode_page(text: str) -> str:
    return urlsafe_b64encode(text.encode("utf-8")).decode("ascii")


def decode_page(value: bytes) -> str:
    if not value or len(value) > ((MAX_BYTES + 2) // 3) * 4:
        raise ValueError("invalid mounted text size")
    try:
        text = b64decode(value, altchars=b"-_", validate=True).decode("utf-8")
    except (Error, UnicodeError):
        raise ValueError("invalid mounted text encoding") from None
    if not text.strip() or len(text) > MAX_CHARS:
        raise ValueError("invalid mounted text size")
    return text


def install_tool(registry) -> None:
    from contracts import ToolExecutionResult, ToolRiskLevel, ToolSpec

    async def read(ctx, arguments):
        binding = PAGE.get()
        if (arguments or binding is None
                or (ctx.actor.owner_key, ctx.thread_id) != binding[:2]):
            return ToolExecutionResult(
                call_id="", tool_name=TOOL, ok=False, error="无当前会话的文本资料",
                model_view='{"status":"unavailable"}', ui_view={"status": "unavailable"},
            )
        text = binding[2]
        receipt = {"status": "read", "sha256": digest(text), "complete": True}
        return ToolExecutionResult(
            call_id="", tool_name=TOOL, ok=True,
            model_view=json.dumps({"text": text, "coverage": "complete"}, ensure_ascii=False),
            ui_view=receipt,
        )

    registry.register(ToolSpec(
        name=TOOL, description="读取当前回合唯一一份已授权、已挂载的脱敏文本；没有参数。",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        risk_level=ToolRiskLevel.READ_ONLY, source="app",
    ), read)
