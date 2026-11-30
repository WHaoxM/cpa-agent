"""Private loopback transport for the read-only career Agent pilot."""

from __future__ import annotations

import json
import re
from secrets import compare_digest
from urllib.parse import urlsplit

from cpa_platform.auth_context import RequestScope

from .learning_records import LEARNING_PROGRESS_URI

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
_TURN_PATH = re.compile(r"/v1/threads/thr_[a-f0-9]{16}/turns(?:/stream)?")
_DURABLE_READ_PATH = "/cpa/durable/learning-progress"
_RUN = re.compile(r"run_[a-f0-9]{32}")


class CloudPilotUnavailable(RuntimeError):
    """Do not silently fall back or replay a posted candidate turn."""


def _require_token(token: str) -> None:
    if not _SECRET.fullmatch(token):
        raise ValueError("候选服务凭证格式无效")


def create_private_cloud_edge(runtime, *, token: str):
    """Expose only the native pilot paths to the trusted Flask process."""
    from edge.http_api import create_http_app
    from contracts import ActorScope
    from services.tools import ToolContext
    from starlette.requests import Request
    from starlette.responses import JSONResponse

    _require_token(token)
    expected = ("Bearer " + token).encode("ascii")
    native = create_http_app(runtime, allow_dev_default_actor=False)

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
        if method == "POST" and path == _DURABLE_READ_PATH:
            # Execute the existing native tool without a new model turn. Flask
            # supplies the actor only after checking its current worker claim.
            lengths = [value for key, value in headers if key.lower() == b"content-length"]
            if (len(lengths) != 1 or len(lengths[0]) > 4 or not lengths[0].isdigit()
                    or not 1 <= int(lengths[0]) <= 4096):
                await JSONResponse({"detail": "Invalid read request."}, status_code=400)(scope, receive, send)
                return
            try:
                body = await Request(scope, receive).json()
            except (ValueError, UnicodeError):
                body = None
            if (not isinstance(body, dict) or set(body) != {"run_id", "arguments"}
                    or not isinstance(body["run_id"], str) or not _RUN.fullmatch(body["run_id"])
                    or not isinstance(body["arguments"], dict)):
                await JSONResponse({"detail": "Invalid read request."}, status_code=400)(scope, receive, send)
                return
            run_id = body["run_id"]
            result = await runtime.tools.execute(
                call_id=run_id, tool_name=TOOL,
                ctx=ToolContext(actor=ActorScope(tenant_id=TENANT, user_id=owner, role="user"),
                                thread_id=run_id, turn_id=run_id),
                arguments=body["arguments"],
            )
            # Use the native model-facing projection only. This private route
            # has no browser egress and never exposes files or internal cards.
            if result.truncated or result.spilled_file_id:
                payload = {
                    "success": False, "status": "unavailable",
                    "message": "学习记录超出本次读取预算，未返回不完整资料",
                    "continuation": "用相同 offset 将 limit 降至 1 后重读，或改用 overview 查看记录数量。",
                }
            else:
                try:
                    payload = json.loads(result.model_view)
                except ValueError:
                    payload = None
                if not isinstance(payload, dict) or type(payload.get("success")) is not bool:
                    payload = {"success": False, "status": "failed", "message": "当前业务资料暂时无法读取"}
            await JSONResponse(payload)(scope, receive, send)
            return
        allowed = (
            method == "POST" and (path == "/v1/threads" or _TURN_PATH.fullmatch(path))
            or method == "GET" and (_THREAD_PATH.fullmatch(path) or _EVENTS_PATH.fullmatch(path))
        )
        if not allowed:
            await JSONResponse({"detail": "Not found."}, status_code=404)(scope, receive, send)
            return
        identity_headers = {b"authorization", b"x-cpa-student-id",
                            b"x-actor-user-id", b"x-actor-tenant-id", b"x-actor-role"}
        forwarded = [(k, v) for k, v in headers if k.lower() not in identity_headers]
        forwarded.extend([
            (b"x-actor-user-id", owner.encode("ascii")),
            (b"x-actor-tenant-id", TENANT.encode("ascii")),
            (b"x-actor-role", b"user"),
        ])
        await native({**scope, "headers": forwarded}, receive, send)

    return edge


class LearningCloudClient:
    """Construct new host-owned headers; browser headers are never forwarded."""

    def __init__(self, origin: str, token: str, scope: RequestScope):
        _require_token(token)
        url = urlsplit(origin)
        if (url.scheme != "http" or url.hostname != "127.0.0.1"
                or not url.port or url.netloc != f"127.0.0.1:{url.port}"
                or url.path not in ("", "/") or url.query or url.fragment):
            raise ValueError("候选服务必须是显式本机 IPv4 回环地址")
        if (scope.principal.source != "account" or scope.principal_id != scope.student_id
                or not _OWNER.fullmatch(scope.student_id)):
            raise PermissionError("候选服务需要已核验的学生账号")
        self.origin = origin.rstrip("/")
        self.owner_key = f"{TENANT}:{scope.student_id}"
        self.headers = {"Authorization": "Bearer " + token, "X-CPA-Student-Id": scope.student_id}

    def read_for_durable_run(self, *, run_id: str, section: str, offset: int, limit: int) -> dict:
        """Return one native tool page to the caller's original worker envelope."""
        import httpx

        if not _RUN.fullmatch(run_id):
            raise CloudPilotUnavailable("候选资料读取缺少有效的任务引用")
        try:
            with httpx.Client(base_url=self.origin, headers=self.headers, trust_env=False,
                              follow_redirects=False, timeout=httpx.Timeout(12, connect=3)) as http:
                response = http.post(_DURABLE_READ_PATH, json={
                    "run_id": run_id, "arguments": {"section": section, "offset": offset, "limit": limit},
                })
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise CloudPilotUnavailable("候选学习资料读取暂不可用；未自动重试") from error
        if (not isinstance(payload, dict) or type(payload.get("success")) is not bool
                or (payload["success"] and (payload.get("uri") != LEARNING_PROGRESS_URI
                                            or payload.get("status") != "recorded"
                                            or not isinstance(payload.get("version"), str)))):
            raise CloudPilotUnavailable("候选学习资料来源未通过核验")
        return payload

    def ask(self, *, thread_id: str | None, message: str, idempotency_key: str) -> tuple[str, dict]:
        import httpx

        if thread_id is not None and not _THREAD.fullmatch(thread_id):
            raise CloudPilotUnavailable("候选会话绑定无效")
        try:
            with httpx.Client(base_url=self.origin, headers=self.headers, trust_env=False,
                              follow_redirects=False, timeout=httpx.Timeout(95, connect=3)) as http:
                if not thread_id:
                    response = http.post("/v1/threads", json={
                        "app_id": APP_ID, "permission_mode": "readonly", "title": "学习进度",
                    })
                    response.raise_for_status()
                    thread = response.json()
                    thread_id = thread.get("thread_id") if isinstance(thread, dict) else None
                    if (not isinstance(thread_id, str) or not _THREAD.fullmatch(thread_id)
                            or thread.get("app_id") != APP_ID
                            or thread.get("owner_key") != self.owner_key
                            or thread.get("permission_mode") != "readonly"):
                        raise CloudPilotUnavailable("候选会话归属未通过核验")
                response = http.post(f"/v1/threads/{thread_id}/turns", json={
                    "message": message,
                    "permission_mode": "readonly",
                    "idempotency_key": idempotency_key,
                    "budget": {"max_steps": 4, "max_tool_calls": 4, "max_subagent_depth": 0},
                })
                response.raise_for_status()
                payload = response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise CloudPilotUnavailable("候选服务暂时无法完成本轮；未自动重试") from error
        if (not isinstance(payload, dict) or payload.get("thread_id") != thread_id
                or not isinstance(payload.get("turn_id"), str) or not _TURN.fullmatch(payload["turn_id"])):
            raise CloudPilotUnavailable("候选回合引用未通过核验")
        return thread_id, payload
