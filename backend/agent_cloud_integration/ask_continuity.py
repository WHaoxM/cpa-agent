"""Pilot the plain Ask model call, not the owner session or its history."""

import hashlib
import os

from cpa_platform.redaction import redact_text

from . import ask_history, task_step_budget
from .flask_ask import candidate_account_authority
from .task_worker import _model_release, _settle_receipt
from .transport import CloudPilotUnavailable


class AskModelCall:
    """Per-request adapter for the final, no-tool branch of the host Ask pipeline."""

    def __init__(self, client, *, lease, session_id):
        self.client = client
        self.lease = lease
        self.session_id = session_id
        self.used = False

    def __call__(self, *, messages, max_tokens, lookup=False):
        from app.services.agent_runtime.budget import current_usage_ledger, require_turn_token_capacity

        flag = "CPA_AGENT_CLOUD_ASK_LOOKUP" if lookup else "CPA_AGENT_CLOUD_ASK_CONTINUITY"
        if os.environ.get(flag) != "true":
            return None
        ledger = current_usage_ledger()
        if (ledger is None or ledger["model_calls_reserved"] or self.used):
            return None
        projection = [{"role": m["role"], "content": redact_text(m["content"], max_len=None)} for m in messages]
        if lookup:
            projection[0]["content"] += (
                "\n会话回查工具规则：search 的命中摘要只用于定位。若要根据命中作答，"
                "必须用命中的 message_id 调用 read 读取原消息；未读到原文就说明缺口，不猜测。"
            )
        try:
            history_sha = task_step_budget.history_digest(projection)
        except ValueError:
            return None  # The existing assembler and provider remain responsible outside the pilot.
        release = _model_release()
        out = min(max_tokens, release.get("model_output_cap") or max_tokens)
        inp = min(release["window"] - out - 256, release.get("model_input_cap") or release["window"])
        require_turn_token_capacity(0)
        calls = ledger["calls"]
        model_remaining = ledger["model_call_cap"] - ledger["model_calls_used_before"] - len(calls)
        if ledger["model_calls_used_before"] + len(calls) >= ledger["model_call_cap"]:
            require_turn_token_capacity(1)  # Deny before opening a candidate thread.
        total = ledger["turn_token_cap"] - sum(call["usage"]["total_tokens"] for call in calls)
        if total <= 0:
            require_turn_token_capacity(1)
        lookup_snapshot = None
        lookup_grant = {}
        if lookup:
            tool_remaining = ledger["tool_call_cap"] - ledger["tool_calls_reserved"]
            max_calls = min(4, model_remaining, tool_remaining + 1)
            if max_calls < 3:
                return None
            lookup_snapshot = ask_history.prepared_snapshot(self.client, self.session_id)
            if lookup_snapshot is None:
                return None
            lookup_grant = {"lookup_sha256": ask_history.snapshot_digest(lookup_snapshot), "model_calls": max_calls}
        phase = hashlib.sha256(("ask:" + ledger["usage_turn_id"]).encode()).hexdigest()
        grant = task_step_budget.validate_grant({
            "phase": phase, "input": inp, "output": out, "total": total,
            "model": release["model"], "tokenizer": release["tokenizer"], "history_sha256": history_sha,
            **lookup_grant,
        })

        self.lease.assert_held()
        with candidate_account_authority(self.client):
            pass

        def bind(binding):
            self.lease.assert_held()
            self.used = True
            ledger["candidate_step"] = binding

        try:
            native, receipt, recovered = self.client.execute_task(
                # The projected current message is already last in the model input.
                message=projection[-1]["content"], grant=grant,
                bind_dispatch=bind, history_messages=projection, lookup_snapshot=lookup_snapshot,
            )
            self.lease.assert_held()
            if lookup:
                return _settle_lookup(native, receipt, grant, release)
            result = _settle_receipt(native, receipt, recovered, grant, release,
                                     lambda: True, model_stage="agent_cloud_ask_model")
        except RuntimeError as error:
            raise CloudPilotUnavailable("候选答复未完成验证；请返回原会话确认或重试。") from error
        return result["reply"]


def _settle_lookup(native, receipt, grant, release):
    from app.services.agent_runtime.budget import (
        ContextWindowStatus, record_model_call, require_turn_token_capacity, reserve_tool_call_capacity,
    )

    calls = receipt.get("lookup_calls") if isinstance(receipt, dict) else None
    if (not isinstance(calls, list) or not 1 <= len(calls) == receipt.get("attempts") <= grant["model_calls"]
            or receipt.get("grant") != task_step_budget.grant_digest(grant)
            or receipt.get("output") != grant["output"]):
        raise RuntimeError("turn_token_usage_unverified")
    keys = ("prompt_tokens", "completion_tokens", "total_tokens")
    totals = dict.fromkeys(keys, 0)
    for call in calls:
        if not isinstance(call, dict):
            raise RuntimeError("turn_token_usage_unverified")
        estimate, usage, finish = call.get("estimate"), call.get("usage"), call.get("finish")
        if (type(estimate) is not int or not 0 < estimate <= grant["input"] or not isinstance(usage, dict)
                or set(usage) != set(keys) or any(type(v) is not int or v < 0 for v in usage.values())
                or usage["total_tokens"] < usage["prompt_tokens"] + usage["completion_tokens"]
                or usage["prompt_tokens"] > grant["input"] or usage["completion_tokens"] > grant["output"]):
            raise RuntimeError("turn_token_usage_unverified")
        out = grant["output"]
        require_turn_token_capacity(out, estimated_input_tokens=estimate)
        record_model_call(
            provider=release["provider"], model=release["model"], stage="agent_cloud_ask_history",
            usage=usage, preflight=ContextWindowStatus(
                release["provider"], release["model"], release["window"], grant["input"], estimate,
                grant["input"] - estimate, out, True, "shared_text_estimate", "native_bound_estimate"),
            finish_reason=finish,
        )
        for key in keys:
            totals[key] += usage[key]
    native_usage = native.get("usage") or {}
    if (native_usage.get("authoritative") is not True or any(native_usage.get(k) != v for k, v in totals.items())
            or totals["total_tokens"] > grant["total"] or native.get("steps") != len(calls)
            or calls[-1]["finish"] != "stop" or receipt.get("stop") is not None
            or native.get("status") != "completed" or not native.get("reply")):
        raise RuntimeError("task_model_result_incomplete")
    tools = native.get("tool_calls") or []
    if any(not isinstance(t, dict) or t.get("tool") != ask_history.TOOL for t in tools):
        raise RuntimeError("task_model_result_incomplete")
    if tools:
        reserve_tool_call_capacity(len(tools), stage="agent_cloud_ask_history")
    public = []
    positions = {}
    completed = set()
    for item in tools:
        view = item.get("ui_view") or {}
        ok = item.get("ok") is True and not item.get("truncated")
        if ok and view.get("action") == "read":
            mid = view.get("message_id")
            if isinstance(mid, str) and view.get("offset") == positions.get(mid, 0):
                next_offset = view.get("next_offset")
                if type(next_offset) is int and next_offset > view["offset"]:
                    positions[mid] = next_offset
                elif next_offset is None and view.get("status") == "completed":
                    completed.add(mid)
        public.append({"tool_name": ask_history.TOOL, "status": "done" if ok else "unavailable",
                       "parameters": {"action": view.get("action")}})
    incomplete = bool(tools and not completed)
    return {
        "reply": ("本轮没有完成原消息的读取，不能把命中摘要当作原文。请提供更明确的关键词，"
                  "或直接粘贴要核对的片段。" if incomplete else native["reply"]),
        "tool_calls": public, "incomplete": incomplete,
    }
