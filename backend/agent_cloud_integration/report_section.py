"""Bounded original report chapters, served through the native read-only tool."""

from hashlib import sha256
import json
import re

TOOL = "career_resume_report_section"
APP_ID = "cpa_resume_report_section"
PAGE_SIZE = 3
MAX_ROWS = 9
MAX_STEPS = 7
_INVENTORY = re.compile(r"列出这份报告的章节目录[。？?]?")
_CHAPTER = re.compile(r"列出这份报告中「([^「」\r\n]{1,60})」章节的条目[。？?]?")
_SECTION = re.compile(r"chapters|chapter:[a-z][a-z0-9_]{0,79}")


def selection(message):
    """None is not an explicit read; an empty string is the chapter inventory."""
    text = message.strip() if isinstance(message, str) else ""
    if _INVENTORY.fullmatch(text):
        return ""
    chosen = _CHAPTER.fullmatch(text)
    return chosen.group(1) if chosen else None


def _packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def validate(source):
    from .resume_report import URI, _VERSION

    if (not isinstance(source, dict) or set(source) != {"uri", "version", "status", "title", "section", "rows"}
            or not isinstance(source["uri"], str) or not URI.fullmatch(source["uri"])
            or not isinstance(source["version"], str) or not _VERSION.fullmatch(source["version"])
            or source["status"] not in ("partial", "completed")
            or not isinstance(source["section"], str) or not _SECTION.fullmatch(source["section"])
            or not isinstance(source["title"], str) or not 1 <= len(source["title"]) <= 100):
        raise ValueError("invalid bound report section")
    rows = source["rows"]
    if (not isinstance(rows, list) or len(rows) > MAX_ROWS
            or any(not isinstance(row, str) or not 1 <= len(row) <= 360 for row in rows)
            or len(_packed(source).encode("utf-8")) > 10_000):
        raise ValueError("bounded report section exceeded")
    return source


def page_view(source, offset):
    items = source["rows"][offset:offset + PAGE_SIZE]
    total = len(source["rows"])
    end = offset + len(items)
    coverage = {"offset": offset, "returned": len(items), "total": total,
                "next_offset": end if end < total else None}
    return items, coverage


def receipt(source, offset):
    _, coverage = page_view(source, offset)
    return {"status": "read", "section": source["section"], "version": source["version"],
            "sha256": sha256(_packed(source).encode("utf-8")).hexdigest(), "coverage": coverage}


def _values(value):
    if isinstance(value, str):
        if value.strip():
            yield value
    elif isinstance(value, (float, int)) and not isinstance(value, bool):
        yield str(value)
    elif isinstance(value, dict):
        for field in value.values():
            yield from _values(field)
    elif isinstance(value, list):
        for field in value:
            yield from _values(field)


def rows_for(section, items):
    rows = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("unsupported report entry")
        if section == "chapters":
            title, count = item.get("title"), item.get("item_count")
            if not isinstance(title, str) or not title or type(count) is not int or count < 0:
                raise ValueError("invalid report inventory row")
            rows.append(f"{title}：{count} 项")
        else:
            label, fields = item.get("label"), item.get("fields")
            if not isinstance(label, str) or not label or not isinstance(fields, dict):
                raise ValueError("invalid report chapter row")
            values = list(dict.fromkeys(v for v in _values(fields) if v != label))
            rows.append(label + ("：" + "；".join(values) if values else ""))
    return rows


def source_reply(source):
    label = source["title"]
    lines = [f"原报告「{label}」共 {len(source['rows'])} 项。"]
    lines.extend("- " + row for row in source["rows"])
    if source["status"] == "partial":
        lines.append("整份报告仍有章节待补充；以上只列出当前版本该范围已保存的条目。")
    lines.append("这是报告原记录，不代表对简历事实或能力的独立核验。")
    return "\n".join(lines)


def install_tool(registry, context):
    from contracts import ToolExecutionResult, ToolRiskLevel, ToolSpec

    async def read(ctx, arguments):
        bound = context.get()
        offset = arguments.get("offset", 0)
        if (set(arguments) - {"offset"} or bound is None or (ctx.actor.owner_key, ctx.thread_id) != bound[:2]
                or "section" not in bound[2] or type(offset) is not int):
            return ToolExecutionResult(call_id="", tool_name=TOOL, ok=False, error="没有本轮已授权的报告章节")
        source = bound[2]
        seen = bound[3]
        if (offset != len(seen) * PAGE_SIZE
                or offset not in range(0, max(1, len(source["rows"])), PAGE_SIZE)):
            return ToolExecutionResult(call_id="", tool_name=TOOL, ok=False, error="请使用工具返回的 next_offset")
        rows, coverage = page_view(source, offset)
        next_offset = coverage["next_offset"]
        seen.append(offset)
        return ToolExecutionResult(
            call_id="", tool_name=TOOL, ok=True,
            model_view=_packed({"title": source["title"], "rows": rows, "coverage": coverage}),
            ui_view=receipt(source, offset), has_more=next_offset is not None, next_offset=next_offset,
            source_refs=[{"kind": "career_resource", "uri": source["uri"], "version": source["version"]}],
        )

    registry.register(ToolSpec(
        name=TOOL, description="分页读取本轮唯一绑定的报告章节或章节目录；从 0 开始，按 next_offset 读到文末。",
        input_schema={"type": "object", "additionalProperties": False,
                      "properties": {"offset": {"type": "integer", "minimum": 0, "default": 0}}},
        risk_level=ToolRiskLevel.READ_ONLY, source="app",
    ), read)


class RequireCompleteSection:
    """Use the native turn-stopping hook instead of trusting early model prose."""

    name = "cpa_require_complete_report_section"

    def __init__(self, context):
        self.context = context

    def setup(self, registrar):
        def confirm_coverage(ctx):
            bound = self.context.get()
            if (bound is None or (ctx.actor.owner_key, ctx.thread_id) != bound[:2]
                    or "section" not in bound[2]):
                return None
            expected = range(0, max(1, len(bound[2]["rows"])), PAGE_SIZE)
            if len(bound[3]) == len(expected):
                return None
            offset = expected[len(bound[3])]
            return (f"报告读取未完成。下一条必须调用 {TOOL}，参数 offset={offset}；"
                    "不要把已读的第一页或当前答复当成全部。")

        registrar.on_turn_stopping(confirm_coverage)
