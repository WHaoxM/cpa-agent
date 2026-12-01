"""Narrow, read-only turn input for an explicitly referenced resume report."""

from contextvars import ContextVar
from hashlib import sha256
import json
import re

APP_ID = "cpa_resume_report"
TOOL = "career_resume_report_limits"
BODY_FIELD = "cpa_resume_report_limits"
ENGINE = "agent_cloud_resume_report"
SOURCE = ContextVar("cpa_resume_report_limits", default=None)
URI = re.compile(r"career://me/resume-reports/(resume_[0-9a-f]{32})")
_VERSION = re.compile(r"task_[A-Za-z0-9]{1,64}")
_REPORT = r"(?:这份(?:简历诊断)?报告|该报告|报告|它)"
_INTENT = re.compile(
    r"(?:请按这份已引用简历诊断报告原文说明[：:]\s*)?"
    r"(?:" + _REPORT + r"(?:现在|目前)?(?:的状态是什么|状态如何|是否完整|"
    r"有哪些限制(?:或未完成的章节)?|有哪些未完成的章节)"
    r"|(?:请)?(?:列出|说明)" + _REPORT + r"(?:的)?(?:状态和限制|限制|未完成的章节))"
    r"[？?。.]?(?:\s*不要假定完整[。.]?)?"
)
_SECTION = re.compile(r"[a-z][a-z0-9_]{0,79}")
_LABELS = {
    "unparsed_source_pages": "原文件尚未提取的页面",
    "evidence_grounded_semantic_analysis": "基于证据的语义分析",
    "resume_based_role_directions": "基于简历的岗位方向",
    "resume_expression_advice": "简历表达建议",
}


def selects(uri, message):
    # A mixed request (for example asking for a new plan) stays in the legacy
    # path rather than receiving only the pilot's deterministic source readback.
    return (isinstance(uri, str) and bool(URI.fullmatch(uri)) and isinstance(message, str)
            and len(message) <= 240 and bool(_INTENT.fullmatch(message.strip())))


def validate(payload):
    keys = {"uri", "version", "status", "missing_sections", "limitations"}
    if (not isinstance(payload, dict) or payload.keys() != keys
            or not isinstance(payload["uri"], str) or not URI.fullmatch(payload["uri"])
            or not isinstance(payload["version"], str) or not _VERSION.fullmatch(payload["version"])
            or payload["status"] not in ("partial", "completed")):
        raise ValueError("invalid report source")
    missing, limits = payload["missing_sections"], payload["limitations"]
    if (not isinstance(missing, list) or len(missing) > 8
            or not all(isinstance(s, str) and _SECTION.fullmatch(s) for s in missing)
            or not isinstance(limits, list) or len(limits) > 8
            or not all(isinstance(s, str) and 0 < len(s) <= 300 for s in limits)
            or payload["status"] == "completed" and missing
            or len(_packed(payload).encode("utf-8")) > 4096):
        raise ValueError("report source exceeds its contract")
    return payload


def _packed(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def receipt(payload):
    return {"status": "read", "sha256": sha256(_packed(payload).encode("utf-8")).hexdigest(),
            "report_status": payload["status"]}


def source_reply(payload):
    # Read the saved factual fields verbatim; never ask the model to complete
    # an absent chapter or to infer what a partial status means.
    status = "部分章节待补充" if payload["status"] == "partial" else "已生成"
    lines = ["这份简历诊断报告的状态：" + status + "。"]
    if payload["missing_sections"]:
        lines.append("未完成的章节：" + "、".join(_LABELS.get(s, s) for s in payload["missing_sections"]) + "。")
    if payload["limitations"]:
        lines.extend(["原报告注明的限制：", *("- " + s for s in payload["limitations"])])
    lines.append("本轮只读取了报告状态和限制，不代表已读其他章节或已核验简历事实。")
    return "\n".join(lines)


def install_tool(registry):
    from contracts import ToolExecutionResult, ToolRiskLevel, ToolSpec

    async def read(ctx, arguments):
        binding = SOURCE.get()
        if (arguments or binding is None or "section" in binding[2]
                or (ctx.actor.owner_key, ctx.thread_id) != binding[:2]):
            return ToolExecutionResult(
                call_id="", tool_name=TOOL, ok=False, error="没有本轮已授权的报告",
                model_view='{"status":"unavailable"}', ui_view={"status": "unavailable"},
            )
        payload = binding[2]
        return ToolExecutionResult(
            call_id="", tool_name=TOOL, ok=True, model_view=_packed(payload), ui_view=receipt(payload),
            source_refs=[{"kind": "career_resource", "uri": payload["uri"], "version": payload["version"]}],
        )

    registry.register(ToolSpec(
        name=TOOL, description="读取本轮唯一绑定的简历诊断报告状态、缺失章节和原报告注明的限制。",
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
        risk_level=ToolRiskLevel.READ_ONLY, source="app",
    ), read)
