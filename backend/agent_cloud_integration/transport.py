"""Private loopback transport for the read-only career Agent pilot."""

from __future__ import annotations

import json
import re
from secrets import compare_digest
from urllib.parse import urlsplit

from cpa_platform.auth_context import RequestScope
from . import resume_report, task_step_budget, text_attachment

APP_ID = "cpa_learning_progress"
TENANT = "cpa"
TOOL = "career_learning_progress"
THREAD_CONTEXT_KEY = "_cloud_learning_thread"
_OWNER = re.compile(r"acct_[a-f0-9]{32}")
_THREAD = re.compile(r"thr_[a-f0-9]{16}")
_TURN = re.compile(r"trn_[a-f0-9]{16}")
_SECRET = re.compile(r"[A-Za-z0-9_-]{43,128}")
_THREAD_PATH = re.compile(r"/v1/threads/thr_[a-f0-9]{16}")
_EVENTS_PATH = re.compile(r"/v1/threads/thr_[a-f0-9]{16}/events")
_TASK_RESULT_PATH = re.compile(r"/v1/threads/(thr_[a-f0-9]{16})/task-result")
_TURN_PATH = re.compile(r"/v1/threads/thr_[a-f0-9]{16}/turns(?:/stream)?")
_MAX_MOUNTED_TURN_BYTES = 512 * 1024


class CloudPilotUnavailable(RuntimeError):
    """Do not silently fall back or replay a posted candidate turn."""


class CloudPilotAuthorizationChanged(PermissionError):
    """The admitted account generation can no longer publish a candidate turn."""


class CloudTaskOutcomeUnknown(RuntimeError):
    """A posted model step could not be reconciled; never fall back or re-post."""


def _require_token(token: str) -> None:
    if not _SECRET.fullmatch(token):
        raise ValueError("候选服务凭证格式无效")


def loopback_port(origin: str) -> int:
    """Use the same origin constraint on both ends of the private connection."""
    url = urlsplit(origin)
    port = url.port
    if (url.scheme != "http" or url.hostname != "127.0.0.1"
            or not port or url.netloc != f"127.0.0.1:{port}"
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("候选服务必须是显式本机 IPv4 回环地址")
    return port


def create_private_cloud_edge(runtime, *, token: str, enable_text_attachments=False,
                              enable_resume_reports=False, enable_task_steps=False, enable_history_lookup=False,
                              enable_structured_steps=False, enable_learning_task=False):
    """Expose only the native pilot paths to the trusted Flask process."""
    from edge.http_api import create_http_app
    from contracts import ActorScope, ExplicitContext, PermissionMode, TurnBudget, TurnRequest
    from starlette.requests import ClientDisconnect, Request
    from starlette.responses import JSONResponse
    from . import report_section

    _require_token(token)
    expected = ("Bearer " + token).encode("ascii")
    native = create_http_app(runtime, allow_dev_default_actor=False)
    bound_profiles = {
        text_attachment.APP_ID: (enable_text_attachments, text_attachment.BODY_FIELD,
                                 text_attachment.validate_text, text_attachment.PAGE),
        resume_report.APP_ID: (enable_resume_reports, resume_report.BODY_FIELD,
                               resume_report.validate, resume_report.SOURCE),
        report_section.APP_ID: (enable_resume_reports, resume_report.BODY_FIELD,
                                report_section.validate, resume_report.SOURCE),
        task_step_budget.APP_ID: (enable_task_steps, task_step_budget.BODY_FIELD,
                                  task_step_budget.ModelCall, task_step_budget.ACTIVE),
    }

    async def edge(scope, receive, send):
        if scope["type"] != "http":
            await native(scope, receive, send)
            return
        client = scope.get("client")
        headers = scope.get("headers", [])
        auth = [v for k, v in headers if k.lower() == b"authorization"]
        owners = [v for k, v in headers if k.lower() == b"x-cpa-student-id"]
        owner = owners[0].decode("ascii", errors="replace") if len(owners) == 1 else ""
        if (not client or client[0] != "127.0.0.1" or len(auth) != 1
                or not compare_digest(auth[0], expected) or not _OWNER.fullmatch(owner)):
            await JSONResponse({"detail": "Trusted CPA request required."}, status_code=401)(scope, receive, send)
            return
        path, method = scope["path"], scope["method"]
        task_result = _TASK_RESULT_PATH.fullmatch(path)
        if enable_task_steps and method == "GET" and task_result:
            actor = ActorScope(tenant_id=TENANT, user_id=owner, role="user")
            phases = Request(scope, receive).query_params.getlist("phase")
            recovered = task_step_budget.load_receipt(
                runtime.store, actor=actor, thread_id=task_result.group(1), phase=phases[0],
            ) if len(phases) == 1 else None
            if recovered is None:
                await JSONResponse({"detail": "Task receipt not found."}, status_code=404)(scope, receive, send)
                return
            result, receipt = recovered
            await JSONResponse(
                result.model_dump(mode="json"),
                headers={task_step_budget.RECEIPT_HEADER: json.dumps(receipt, separators=(",", ":"))},
            )(scope, receive, send)
            return
        allowed = (
            method == "POST" and (path == "/v1/threads" or _TURN_PATH.fullmatch(path))
            or method == "GET" and (_THREAD_PATH.fullmatch(path) or _EVENTS_PATH.fullmatch(path))
        )
        if not allowed:
            await JSONResponse({"detail": "Not found."}, status_code=404)(scope, receive, send)
            return
        identity_headers = {b"authorization", b"x-cpa-student-id",
                            b"x-actor-user-id", b"x-actor-tenant-id", b"x-actor-role",
                            b"x-cpa-mounted-text"}
        forwarded = [(k, v) for k, v in headers if k.lower() not in identity_headers]
        forwarded.extend([
            (b"x-actor-user-id", owner.encode("ascii")),
            (b"x-actor-tenant-id", TENANT.encode("ascii")),
            (b"x-actor-role", b"user"),
        ])
        turn_thread = path.split("/")[3] if method == "POST" and _TURN_PATH.fullmatch(path) else None
        if turn_thread:
            actor = ActorScope(tenant_id=TENANT, user_id=owner, role="user")
            thread = runtime.store.get_thread(actor, turn_thread)
            binding_spec = bound_profiles.get(thread.app_id) if thread is not None else None
            if binding_spec is not None:
                enabled, field, validate, context = binding_spec
                try:
                    incoming = Request(scope, receive)
                    if (not enabled
                            or incoming.headers.get("content-type", "").split(";")[0] != "application/json"):
                        raise ValueError("mounted text profile is unavailable")
                    body = bytearray()
                    async for chunk in incoming.stream():
                        if len(body) + len(chunk) > _MAX_MOUNTED_TURN_BYTES:
                            raise ValueError("mounted turn exceeds its transport budget")
                        body.extend(chunk)
                    payload = json.loads(body)
                    if not isinstance(payload, dict):
                        raise ValueError("invalid turn payload")
                    source = validate(payload.pop(field, None))
                    if any(spec[1] in payload for spec in bound_profiles.values()):
                        raise ValueError("multiple bound contexts")
                    is_task = isinstance(source, task_step_budget.ModelCall)
                    is_section = thread.app_id == report_section.APP_ID
                    if is_section:
                        payload["budget"] = {
                            "max_steps": report_section.MAX_STEPS,
                            "max_tool_calls": report_section.MAX_ROWS // report_section.PAGE_SIZE,
                            "max_subagent_depth": 0,
                        }
                    if is_task:
                        from .ask_history import BODY_FIELD as LOOKUP_FIELD
                        from .task_learning import FIELD as LEARNING_FIELD

                        source.bind_messages(
                            payload.pop(task_step_budget.MESSAGES_FIELD, None),
                            payload.pop(task_step_budget.HISTORY_FIELD, None),
                        )
                        if not enable_history_lookup and ("lookup_sha256" in source.grant or LOOKUP_FIELD in payload):
                            raise ValueError("history lookup profile disabled")
                        source.bind_lookup(payload.pop(LOOKUP_FIELD, None))
                        if not enable_learning_task and ("learning_sha256" in source.grant or LEARNING_FIELD in payload):
                            raise ValueError("learning task step disabled")
                        source.bind_learning(payload.pop(LEARNING_FIELD, None))
                        if not enable_structured_steps and ("format_sha256" in source.grant
                                                            or task_step_budget.FORMAT_FIELD in payload):
                            raise ValueError("structured step disabled")
                        source.bind_format(payload.pop(task_step_budget.FORMAT_FIELD, None))
                        if (path.endswith("/stream") or set(payload) - {"message", "idempotency_key"}
                                or payload.get("idempotency_key") != "cpa-task-" + source.grant["phase"]
                                or runtime.store.list_turns(actor, turn_thread)):
                            raise ValueError("invalid bounded task request")
                        steps = source.grant.get("model_calls", 1)
                        task_request = TurnRequest(
                            actor=actor, thread_id=turn_thread, app_id=task_step_budget.APP_ID,
                            explicit_context=ExplicitContext(message=payload.get("message")),
                            permission_mode=PermissionMode.READONLY, idempotency_key=payload["idempotency_key"],
                            budget=TurnBudget.model_validate({
                                "max_steps": steps, "max_tool_calls": max(1, steps - 1), "max_subagent_depth": 0,
                                "context": {"reserve_output_tokens": max(256, source.grant["output"])},
                            }),
                        )
                    native_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                except (ClientDisconnect, ValueError):
                    await JSONResponse({"detail": "Invalid bound context."}, status_code=400)(scope, receive, send)
                    return
                clean_headers = [(k, v) for k, v in forwarded if k.lower() not in
                                 {b"content-length", b"transfer-encoding"}]
                clean_headers.append((b"content-length", str(len(native_body)).encode("ascii")))
                body_received = False

                async def receive_native_body():
                    nonlocal body_received
                    if body_received:
                        return await receive()
                    body_received = True
                    return {"type": "http.request", "body": native_body, "more_body": False}

                binding_value = (actor.owner_key, turn_thread, source)
                if is_section:
                    binding_value += ([],)
                binding = context.set(binding_value)

                try:
                    if is_task:
                        result = await runtime.harness.run_turn(task_request, include_memory=False)
                        receipt = task_step_budget.persist_receipt(runtime.store, result, source)
                        await JSONResponse(
                            result.model_dump(mode="json"),
                            headers={task_step_budget.RECEIPT_HEADER: json.dumps(receipt, separators=(",", ":"))},
                        )(scope, receive, send)
                    else:
                        await native({**scope, "headers": clean_headers}, receive_native_body, send)
                finally:
                    context.reset(binding)
                return
        await native({**scope, "headers": forwarded}, receive, send)

    return edge


class LearningCloudClient:
    """Construct new host-owned headers; browser headers are never forwarded."""

    def __init__(self, origin: str, token: str, scope: RequestScope, *,
                 auth_epoch: int, attachment_id: str | None = None, report_uri: str | None = None,
                 ask_continuity: bool = False):
        _require_token(token)
        loopback_port(origin)
        if (scope.principal.source != "account" or scope.principal_id != scope.student_id
                or not _OWNER.fullmatch(scope.student_id) or type(auth_epoch) is not int):
            raise PermissionError("候选服务需要已核验的学生账号")
        self.origin = origin.rstrip("/")
        self.student_id = scope.student_id
        self.auth_epoch = auth_epoch
        self.owner_key = f"{TENANT}:{scope.student_id}"
        self.headers = {"Authorization": "Bearer " + token, "X-CPA-Student-Id": scope.student_id}
        self.attachment_id = attachment_id
        self.report_uri = report_uri
        self.ask_continuity = ask_continuity

    def ask(self, *, thread_id: str | None, message: str, idempotency_key: str,
            document_page: str | None = None, report_source: dict | None = None) -> tuple[str, dict]:
        import httpx
        from . import report_section

        if thread_id is not None and not _THREAD.fullmatch(thread_id):
            raise CloudPilotUnavailable("候选会话绑定无效")
        if bool(self.attachment_id) != bool(document_page) or (document_page and thread_id):
            raise CloudPilotUnavailable("候选附件必须绑定本轮已核验文本")
        if (bool(self.report_uri) != bool(report_source)
                or report_source and (document_page or thread_id or report_source.get("uri") != self.report_uri)):
            raise CloudPilotUnavailable("候选报告必须绑定本轮已核验来源")
        app_id, title = APP_ID, "学习进度"
        if document_page:
            app_id, title = text_attachment.APP_ID, "会话附件"
        elif report_source:
            app_id = report_section.APP_ID if "section" in report_source else resume_report.APP_ID
            title = "简历诊断报告"
        try:
            with httpx.Client(base_url=self.origin, headers=self.headers, trust_env=False,
                              follow_redirects=False, timeout=httpx.Timeout(95, connect=3)) as http:
                if not thread_id:
                    thread_id = self._create_thread(http, app_id, title)
                turn_body = {
                    "message": message,
                    "permission_mode": "readonly",
                    "idempotency_key": idempotency_key,
                    "budget": {"max_steps": 4, "max_tool_calls": 4, "max_subagent_depth": 0},
                }
                if document_page is not None:
                    turn_body[text_attachment.BODY_FIELD] = text_attachment.validate_text(document_page)
                if report_source is not None:
                    validate = report_section.validate if app_id == report_section.APP_ID else resume_report.validate
                    turn_body[resume_report.BODY_FIELD] = validate(report_source)
                response = http.post(f"/v1/threads/{thread_id}/turns", json=turn_body)
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise CloudPilotUnavailable("候选服务暂时无法完成本轮；未自动重试") from error
        if (not isinstance(payload, dict) or payload.get("thread_id") != thread_id
                or not isinstance(payload.get("turn_id"), str) or not _TURN.fullmatch(payload["turn_id"])):
            raise CloudPilotUnavailable("候选回合引用未通过核验")
        return thread_id, payload

    def _create_thread(self, http, app_id, title):
        response = http.post("/v1/threads", json={
            "app_id": app_id, "permission_mode": "readonly", "title": title,
        })
        response.raise_for_status()
        thread = response.json()
        thread_id = thread.get("thread_id") if isinstance(thread, dict) else None
        if (not isinstance(thread_id, str) or not _THREAD.fullmatch(thread_id)
                or thread.get("app_id") != app_id or thread.get("owner_key") != self.owner_key
                or thread.get("permission_mode") != "readonly"):
            raise CloudPilotUnavailable("候选会话归属未通过核验")
        return thread_id

    def execute_task(self, *, message, grant, bind_dispatch, document_messages=None, history_messages=None,
                     lookup_snapshot=None, response_format=None, learning_snapshot=None):
        """Bind once before POST; if the response is lost, GET only that result."""
        import httpx
        from .ask_history import BODY_FIELD as LOOKUP_FIELD
        from .task_learning import FIELD as LEARNING_FIELD

        grant = task_step_budget.validate_grant(grant)
        digest = task_step_budget.grant_digest(grant)
        with httpx.Client(base_url=self.origin, headers=self.headers, trust_env=False,
                          follow_redirects=False, timeout=httpx.Timeout(95, connect=3)) as http:
            try:
                thread_id = self._create_thread(http, task_step_budget.APP_ID, "受限任务步骤")
            except (httpx.HTTPError, ValueError) as error:
                raise CloudPilotUnavailable("候选会话未建立，未提交模型请求") from error

            binding = {"thread_id": thread_id, "phase": grant["phase"], "grant_sha256": digest,
                       "grant": grant}
            bind_dispatch(binding)
            try:
                payload, receipt = self._checked_task_response(http.post(f"/v1/threads/{thread_id}/turns", json={
                    "message": message, "idempotency_key": "cpa-task-" + grant["phase"],
                    task_step_budget.BODY_FIELD: grant,
                    **({task_step_budget.MESSAGES_FIELD: document_messages} if document_messages is not None else {}),
                    **({task_step_budget.HISTORY_FIELD: history_messages} if history_messages is not None else {}),
                    **({LOOKUP_FIELD: lookup_snapshot} if lookup_snapshot is not None else {}),
                    **({task_step_budget.FORMAT_FIELD: response_format} if response_format is not None else {}),
                    **({LEARNING_FIELD: learning_snapshot} if learning_snapshot is not None else {}),
                }), binding)
                return payload, receipt, False
            except (httpx.HTTPError, ValueError):
                payload, receipt = self._get_task_receipt(http, binding)
                return payload, receipt, True

    @staticmethod
    def _checked_task_response(response, binding):
        response.raise_for_status()
        payload = response.json()
        receipt = json.loads(response.headers.get(task_step_budget.RECEIPT_HEADER, "null"))
        if (not isinstance(payload, dict) or payload.get("thread_id") != binding["thread_id"]
                or not isinstance(payload.get("turn_id"), str) or not _TURN.fullmatch(payload["turn_id"])
                or not isinstance(receipt, dict) or receipt.get("grant") != binding["grant_sha256"]):
            raise ValueError("invalid bound task receipt")
        return payload, receipt

    def _get_task_receipt(self, http, binding):
        import httpx

        try:
            return self._checked_task_response(http.get(
                f"/v1/threads/{binding['thread_id']}/task-result", params={"phase": binding["phase"]},
                timeout=httpx.Timeout(5, connect=3),
            ), binding)
        except (httpx.HTTPError, ValueError):
            raise CloudTaskOutcomeUnknown("candidate_task_receipt_unknown") from None

    def read_task(self, *, binding):
        """Transport for a takeover cannot post a model request or create a thread."""
        import httpx

        with httpx.Client(base_url=self.origin, headers=self.headers, trust_env=False,
                          follow_redirects=False, timeout=httpx.Timeout(5, connect=3)) as http:
            return self._get_task_receipt(http, binding)
