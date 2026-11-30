"""Flask host wiring for one explicitly scoped Ask resource."""

import os
import uuid

from flask import has_request_context
from flask_login import current_user

from cpa_core.agent_bridge.cloud_transport import (
    CloudPilotUnavailable, LearningCloudClient, THREAD_CONTEXT_KEY, TOOL,
)
from cpa_core.agent_bridge.learning_records import LEARNING_PROGRESS_URI

from .egress_pipeline import project_turn


def _cloud_client(scope):
    try:
        return LearningCloudClient(os.environ.get("CPA_AGENT_CLOUD_LEARNING_ORIGIN", ""),
                                   os.environ.get("CPA_AGENT_CLOUD_LEARNING_TOKEN", ""), scope)
    except (ValueError, PermissionError) as error:
        raise CloudPilotUnavailable("候选服务尚未完成本地配置") from error


def read_selected_worker_learning(*, scope, mysql, uri, section, offset, limit):
    """Keep MySQL claim/account checks around exactly one native read."""
    if (has_request_context() or uri != LEARNING_PROGRESS_URI
            or scope.student_id != os.environ.get("CPA_AGENT_CLOUD_LEARNING_STUDENT")):
        return None
    from ...api._helpers import capture_trusted_agent_worker_scope

    identity = capture_trusted_agent_worker_scope()
    if identity is None or identity[0] != scope.principal:
        raise CloudPilotUnavailable("任务资料读取的账号或认领已失效")
    account = mysql.fetch_one(
        "SELECT role,status FROM user_account WHERE id=:sid LIMIT 1", {"sid": scope.student_id},
    )
    if not account or account.get("role") != "student" or account.get("status") != "active":
        raise CloudPilotUnavailable("任务没有已核验的学生账号")
    payload = _cloud_client(scope).read_for_durable_run(
        run_id=identity[2], section=section, offset=offset, limit=limit,
    )
    if capture_trusted_agent_worker_scope() != identity:
        raise CloudPilotUnavailable("任务资料读取后认领已失效；不返回该结果")
    return payload


def client_for_selected_turn(*, scope, message, content_parts, interaction_mode, plan_mode,
                             confirmed_constraints, attachment_ids, voice_turn_id, use_memory):
    """Do not divert unrelated turns or accept client-controlled pilot settings."""
    owner = os.environ.get("CPA_AGENT_CLOUD_LEARNING_STUDENT")
    if not owner or scope.student_id != owner or scope.principal.source != "account":
        return None
    if (interaction_mode != "ask" or plan_mode or confirmed_constraints or attachment_ids
            or voice_turn_id or use_memory is True or not message or not isinstance(content_parts, list)):
        return None
    if not all(isinstance(p, dict) and p.get("type") in {"text", "resource_ref"} for p in content_parts):
        return None
    refs = [p.get("uri") for p in content_parts if p.get("type") == "resource_ref"]
    if refs != [LEARNING_PROGRESS_URI]:
        return None
    if (not has_request_context() or not current_user.is_authenticated
            or current_user.id != owner or current_user.row["role"] != "student"):
        return None
    return _cloud_client(scope)


def run_learning_turn(client, *, message, session_id, context, prepared,
                      admitted_key_sha256=None):
    refs = prepared.get("verified_resource_refs") or []
    if (len(refs) != 1 or refs[0].get("uri") != LEARNING_PROGRESS_URI
            or refs[0].get("status") != "recorded"):
        raise LookupError("当前用户无法引用该学习进度")
    ctx = dict(context) if isinstance(context, dict) else {}
    thread_id, native = client.ask(
        thread_id=ctx.get(THREAD_CONTEXT_KEY), message=message,
        idempotency_key="cpa-learning-" + (admitted_key_sha256 or uuid.uuid4().hex),
    )
    tool_calls = []
    pages = []
    # These are the candidate's actual folded tool completions, not simulated
    # progress. The existing JSON and post-settlement SSE transports both
    # render only these public fields from the shared egress projection.
    for call in native.get("tool_calls") or []:
        if not isinstance(call, dict) or call.get("tool") != TOOL:
            continue
        view = call.get("ui_view") or {}
        got = view.get("source") if isinstance(view, dict) else None
        version = refs[0].get("version")
        same_source = (isinstance(version, str) and bool(version) and isinstance(got, dict)
                       and got.get("uri") == LEARNING_PROGRESS_URI and got.get("version") == version)
        ok = call.get("ok") is True and same_source
        coverage = view.get("coverage") if isinstance(view, dict) else None
        truncated = call.get("truncated") is True
        card = {"tool_name": TOOL, "status": ("partial" if truncated else "done") if ok else "unavailable"}
        returned = coverage.get("returned") if isinstance(coverage, dict) else None
        if type(returned) is int and returned >= 0:
            card["row_count"] = returned
        if ok and not truncated and isinstance(coverage, dict):
            offset, total = coverage.get("offset"), coverage.get("total")
            if (type(returned) is int and type(offset) is int and type(total) is int
                    and 0 <= offset < offset + returned <= total):
                pages.append((offset, offset + returned, total))
        tool_calls.append(card)
    # A successful tail page alone cannot stand in for the whole collection.
    # Count only verified, non-truncated ranges that cover the same version.
    totals = {total for _, _, total in pages}
    end = 0
    for start, stop, _ in sorted(pages):
        if start > end:
            break
        end = max(end, stop)
    sourced = totals == {end} and end > 0
    completed = native.get("status") == "completed" and sourced and bool(native.get("reply"))
    reply = native["reply"] if completed else "这轮没有读到完整且仍是同一版本的学习记录。请核对学习进度后重新引用。"
    public = project_turn({
        "session_id": session_id, "turn_id": native["turn_id"],
        "engine": "agent_cloud_learning", "interaction_mode": "ask",
        "turn_status": "completed" if completed else "partial",
        "reply": reply, "tool_calls": tool_calls,
    }).to_dict()
    ctx[THREAD_CONTEXT_KEY] = thread_id
    ctx["interaction_mode"] = "ask"
    return public, {"_next_session_context": ctx}
