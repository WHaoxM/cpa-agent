"""Settle a native bounded read against the original CPA usage ledger."""

from . import task_step_budget

def settle_bound_read(native, receipt, grant, release, *, tool_name, stage):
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
            provider=release["provider"], model=release["model"], stage=stage,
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
    if any(not isinstance(t, dict) or t.get("tool") != tool_name for t in tools):
        raise RuntimeError("task_model_result_incomplete")
    if tools:
        reserve_tool_call_capacity(len(tools), stage=stage)
    return tools
