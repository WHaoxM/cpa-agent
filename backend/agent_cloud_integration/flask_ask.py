"""Flask host wiring for explicitly scoped candidate Ask turns."""

from contextlib import contextmanager
import os
from pathlib import PurePath
import uuid

from flask import has_request_context
from flask_login import current_user

from cpa_core.career_resources.learning_records import LEARNING_PROGRESS_URI

from app.services.agent_runtime.egress_pipeline import project_turn

from . import resume_report, text_attachment
from .transport import (
    CloudPilotAuthorizationChanged, CloudPilotUnavailable, LearningCloudClient, THREAD_CONTEXT_KEY, TOOL,
)


def client_for_selected_turn(*, scope, message, content_parts, interaction_mode, plan_mode,
                             confirmed_constraints, attachment_ids, voice_turn_id, use_memory):
    """Do not divert unrelated turns or accept client-controlled pilot settings."""
    plain = bool((os.environ.get("CPA_AGENT_CLOUD_ASK_CONTINUITY") == "true"
                  or os.environ.get("CPA_AGENT_CLOUD_ASK_LOOKUP") == "true")
                 and not attachment_ids and isinstance(content_parts, list)
                 and len(content_parts) == 1 and content_parts[0] == {"type": "text", "text": message})
    owner = os.environ.get("CPA_AGENT_CLOUD_ASK_STUDENT" if plain else "CPA_AGENT_CLOUD_LEARNING_STUDENT")
    if not owner or scope.student_id != owner or scope.principal.source != "account":
        return None
    if (interaction_mode != "ask" or plan_mode or confirmed_constraints
            or voice_turn_id or use_memory is True or not message or not isinstance(content_parts, list)):
        return None
    if not all(isinstance(p, dict) for p in content_parts):
        return None
    report_only = os.environ.get("CPA_AGENT_CLOUD_REPORT_ONLY") == "true"
    selected_attachment = selected_report = None
    if plain:
        pass  # Only supplies a model seam; the host still chooses the final Ask path.
    elif attachment_ids:
        if (report_only or os.environ.get("CPA_AGENT_CLOUD_TEXT_ATTACHMENTS") != "true"
                or not isinstance(attachment_ids, list) or len(attachment_ids) != 1
                or not isinstance(attachment_ids[0], str)
                or not all(p.get("type") in {"text", "document"} for p in content_parts)):
            return None
        documents = [p.get("file_id") for p in content_parts if p.get("type") == "document"]
        if documents != attachment_ids or not attachment_ids[0]:
            return None
        selected_attachment = attachment_ids[0]
    else:
        if not all(p.get("type") in {"text", "resource_ref"} for p in content_parts):
            return None
        refs = [p.get("uri") for p in content_parts if p.get("type") == "resource_ref"]
        if refs != [LEARNING_PROGRESS_URI]:
            if (len(refs) != 1 or os.environ.get("CPA_AGENT_CLOUD_RESUME_REPORTS") != "true"
                    or not resume_report.selects(refs[0], message)):
                return None
            selected_report = refs[0]
        elif report_only:
            return None
    if (not has_request_context() or not current_user.is_authenticated
            or current_user.id != owner or current_user.row["role"] != "student"):
        return None
    try:
        return LearningCloudClient(os.environ.get("CPA_AGENT_CLOUD_LEARNING_ORIGIN", ""),
                                   os.environ.get("CPA_AGENT_CLOUD_LEARNING_TOKEN", ""), scope,
                                   auth_epoch=current_user.row.get("auth_epoch"),
                                   attachment_id=selected_attachment, report_uri=selected_report,
                                   ask_continuity=plain)
    except (ValueError, PermissionError) as error:
        raise CloudPilotUnavailable("候选服务尚未完成本地配置") from error


@contextmanager
def candidate_account_authority(client, *, settle=False):
    """Re-check the admitted generation; serialize only publication with revocation."""
    from sqlalchemy import text
    from sqlalchemy.exc import SQLAlchemyError
    from app.services.db import get_mysql_client

    query = "SELECT id,role,status,auth_epoch FROM user_account WHERE id=:sid"
    if settle:
        # Matches the account-row gate used by the existing password change.
        # Do not take this lock across any file, remote model or tool call.
        query += " FOR UPDATE"
    with get_mysql_client().engine.begin() as conn:
        try:
            account = conn.execute(text(query), {"sid": client.student_id}).mappings().one_or_none()
        except SQLAlchemyError as error:
            raise CloudPilotUnavailable("暂时无法核验候选回合的账号授权") from error
        if (account is None or account["id"] != client.student_id or account["role"] != "student"
                or account["status"] != "active" or account["auth_epoch"] != client.auth_epoch):
            raise CloudPilotAuthorizationChanged("账号授权已变化，请重新登录。")
        yield


def prepared_text_page(*, file_id, student_id, session_id, prepared):
    """Take one frozen, complete snapshot of the originally mounted TXT."""
    from app.services.agent_runtime.media.document_access import assert_document_access, read_window
    from app.services.agent_runtime.media.file_store import get_agent_file_service
    from cpa_platform.redaction import redact_text

    if (prepared.get("turn_file_ids") != [file_id] or prepared.get("mount_errors")
            or prepared.get("verified_resource_refs") or prepared.get("verified_task_refs")):
        return None
    meta = get_agent_file_service().get(file_id)
    if (not meta or meta.get("student_id") != student_id or meta.get("session_id") != session_id
            or meta.get("status") != "ready"
            or PurePath(str(meta.get("filename") or "")).suffix.lower() != ".txt"
            or type(meta.get("size_bytes")) is not int
            or not 0 < meta["size_bytes"] <= text_attachment.MAX_BYTES):
        return None
    try:
        assert_document_access(file_id, student_id=student_id, session_id=session_id)
    except PermissionError as error:
        raise LookupError("附件不存在或无访问权限") from error
    window = read_window(file_id, max_chars=text_attachment.MAX_CHARS)
    if not window.complete or window.has_more or not 0 < window.total_chars <= text_attachment.MAX_CHARS:
        return None
    page = redact_text(window.text, max_len=None)
    try:
        return text_attachment.validate_text(page)
    except ValueError:
        return None


def _report_source(*, student_id, uri):
    """Use the authoritative report reader, not user arguments or a new SQL reader."""
    from app.services.db import get_mysql_client
    from app.services.resume_diagnostic_report import (
        ResumeReportNeedsInput, ResumeReportStale, read_resume_diagnostic,
    )
    from cpa_platform.redaction import redact_text

    try:
        report = read_resume_diagnostic(get_mysql_client(), student_id=student_id,
                                        report_id=resume_report.URI.fullmatch(uri).group(1))
    except (ResumeReportNeedsInput, ResumeReportStale) as error:
        raise LookupError("当前用户无法引用该简历报告") from error
    try:
        terms = report.get("limitations")
        return resume_report.validate({
            "uri": uri, "version": report["source_confirmation_task_id"],
            "status": report["status"], "missing_sections": report.get("missing_sections"),
            "limitations": [redact_text(s, max_len=None) if isinstance(s, str) else s for s in terms]
            if isinstance(terms, list) else terms,
        })
    except ValueError:
        return None   # Budget/shape mismatch; do not send a clipped projection.


def prepared_report_source(*, student_id, uri, prepared):
    refs = prepared.get("verified_resource_refs") or []
    if (len(refs) != 1 or refs[0].get("uri") != uri
            or refs[0].get("status") not in ("partial", "completed")
            or prepared.get("verified_task_refs") or prepared.get("turn_file_ids") or prepared.get("mount_errors")):
        raise LookupError("当前用户无法引用该简历报告")
    source = _report_source(student_id=student_id, uri=uri)
    if source is not None and (source["version"], source["status"]) != (refs[0].get("version"), refs[0].get("status")):
        raise LookupError("简历报告的当前来源已变化，请刷新后重新引用")
    return source


def run_resume_report_turn(client, *, message, session_id, context, source, admitted_key_sha256=None):
    _, native = client.ask(
        thread_id=None, message=message, report_source=source,
        idempotency_key="cpa-r1-" + (admitted_key_sha256 or uuid.uuid4().hex),
    )
    verified = native.get("status") == "completed" and any(
        isinstance(call, dict) and call.get("tool") == resume_report.TOOL and call.get("ok") is True
        and not call.get("truncated") and call.get("ui_view") == resume_report.receipt(source)
        for call in native.get("tool_calls") or []
    )
    if verified and _report_source(student_id=client.student_id, uri=client.report_uri) != source:
        raise LookupError("简历报告的当前来源已变化，请刷新后重新引用")
    public = project_turn({
        "session_id": session_id, "turn_id": native["turn_id"],
        "engine": resume_report.ENGINE, "interaction_mode": "ask",
        "turn_status": "completed" if verified else "partial",
        "reply": resume_report.source_reply(source) if verified else "本轮未核验报告状态与限制，请重新引用这份报告重试。",
        "tool_calls": [{"tool_name": resume_report.TOOL, "status": "done" if verified else "unavailable"}],
    }).to_dict()
    # The turn can complete the read even when the authoritative report is partial.
    return public, {"_next_session_context": {**(context or {}), "interaction_mode": "ask"}}


def run_text_attachment_turn(client, *, message, session_id, context, page, admitted_key_sha256=None):
    _, native = client.ask(
        thread_id=None, message=message,
        idempotency_key="cpa-attachment-" + (admitted_key_sha256 or uuid.uuid4().hex),
        document_page=page,
    )
    source = text_attachment.digest(page)
    total = len(page)
    expected = {
        offset: text_attachment.page_coverage(total, offset)
        for offset in range(0, total, text_attachment.PAGE_CHARS)
    }
    witnessed = set()
    for call in native.get("tool_calls") or []:
        if (not isinstance(call, dict) or call.get("tool") != text_attachment.TOOL
                or call.get("ok") is not True or call.get("truncated")):
            continue
        view = call.get("ui_view")
        if not isinstance(view, dict) or view.get("sha256") != source or view.get("status") != "read":
            continue
        coverage = view.get("coverage")
        offset = coverage.get("offset") if isinstance(coverage, dict) else None
        if type(offset) is int and coverage == expected.get(offset):
            witnessed.add(offset)
    delivered = sum(expected[offset]["returned"] for offset in witnessed)
    complete_read = witnessed == expected.keys()
    completed = native.get("status") == "completed" and complete_read and bool(native.get("reply"))
    retry = (f"本轮只核验到附件脱敏文本的 {delivered}/{total} 个字符，不能按全文回答。"
             "请把文件拆成更短的段落后重新附上，或重新发起读取。"
             if not complete_read else "已读取附件，但本轮答复没有完成。请重新附上文件重试。")
    public = project_turn({
        "session_id": session_id, "turn_id": native["turn_id"],
        "engine": "agent_cloud_attachment", "interaction_mode": "ask",
        "turn_status": "completed" if completed else "partial",
        "reply": native["reply"] if completed else retry,
        "tool_calls": [{"tool_name": text_attachment.TOOL,
                        "status": "done" if complete_read else "partial" if witnessed else "unavailable"}],
    }).to_dict()
    # An attachment is scoped to one native call; never reuse its thread for
    # another document or the normal learning context.
    return public, {"_next_session_context": {**(context or {}), "interaction_mode": "ask"}}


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
