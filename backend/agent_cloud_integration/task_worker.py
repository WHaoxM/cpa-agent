"""Host adapter between the already claimed CPA step and one native model turn."""

import hashlib
import os
from pathlib import Path

from cpa_platform.auth_context import Principal, RequestScope

from . import task_step_budget
from .transport import CloudPilotUnavailable, CloudTaskOutcomeUnknown, LearningCloudClient


def release_for_step(student_id, capability, steps, *, no_read_goal):
    if (os.environ.get("CPA_AGENT_CLOUD_TASK_ONLY") != "true"
            or student_id != os.environ.get("CPA_AGENT_CLOUD_TASK_STUDENT")
            or getattr(capability, "execution_pipeline", None) != "student_task_v1"
            or len(steps) != 1 or steps[0]["role"] != "qa"
            or steps[0]["goal"] != no_read_goal or steps[0]["skill_ids"]):
        return None
    from app.services.agent_runtime.budget import model_capability_for

    provider = os.environ.get("LLM_PROVIDER", "")
    model = os.environ.get("LLM_MODEL_NAME", "")
    cap = model_capability_for(provider, model)
    if not cap.context_window_tokens or cap.tokenizer not in ("utf8_bytes_conservative", "tiktoken"):
        raise RuntimeError("task_model_capability_unavailable")
    sources = (__file__, task_step_budget.__file__)
    return {
        "adapter_sha256": hashlib.sha256(b"\x00".join(Path(path).read_bytes() for path in sources)).hexdigest(),
        "provider": provider, "model": model, "tokenizer": cap.tokenizer,
        "window": cap.context_window_tokens, "model_input_cap": cap.max_input_tokens,
        "model_output_cap": cap.max_output_tokens,
    }


def execute_step(*, request_binding, student_id, session_id, run_id, plan_version,
                 step_index, contract, task_usage, message, release,
                 claim_is_current, bind_dispatch):
    from app.services.agent_runtime.budget import current_usage_ledger, require_turn_token_capacity

    ledger = current_usage_ledger()
    if (ledger is None or not contract or (contract.reads or contract.writes)
            or not task_usage or task_usage.get("verified") is not True):
        raise CloudPilotUnavailable("当前任务没有可核验的只读预算")
    budget = contract.budget
    if task_usage["model_calls"] >= budget.max_model_calls:
        require_turn_token_capacity(1)  # canonical pre-dispatch denial
        raise RuntimeError("task_model_grant_mismatch")
    out = min(2048, budget.max_call_output_tokens, budget.max_output_tokens - task_usage["output_tokens"],
              release.get("model_output_cap") or 2048)
    inp = min(budget.max_call_input_tokens, budget.max_input_tokens - task_usage["input_tokens"],
              release["window"] - out - 256, release.get("model_input_cap") or release["window"])
    if out <= 0 or inp <= 0:
        raise RuntimeError("task_model_grant_mismatch")
    phase = task_step_budget.phase_key(run_id, contract.revision, plan_version, step_index)
    grant = task_step_budget.validate_grant({
        "phase": phase, "input": inp, "output": out, "total": ledger["turn_token_cap"],
        "model": release["model"], "tokenizer": release["tokenizer"],
    })
    if not claim_is_current():
        from app.services.agent_runtime.agent_run_store import AgentRunConflict

        raise AgentRunConflict("worker claim or account auth epoch changed before candidate dispatch")
    client = _client(request_binding, student_id, session_id)

    def remember(binding):
        bind_dispatch(binding)
        ledger["candidate_step"] = binding

    native, receipt, recovered = client.execute_task(message=message, grant=grant, bind_dispatch=remember)
    return _settle_receipt(native, receipt, recovered, grant, release, claim_is_current)


def recover_step(*, request_binding, student_id, session_id, binding, release, claim_is_current):
    """Use only the previously granted phase; this function cannot send a POST."""
    from app.services.agent_runtime.budget import current_usage_ledger

    ledger = current_usage_ledger()
    grant = binding["grant"]
    ledger["candidate_step"] = binding
    if grant["model"] != release["model"] or grant["tokenizer"] != release["tokenizer"]:
        raise CloudTaskOutcomeUnknown("candidate_task_grant_changed")
    if not claim_is_current():
        from app.services.agent_runtime.agent_run_store import AgentRunConflict

        raise AgentRunConflict("worker claim or account auth epoch changed before candidate readback")
    client = _client(request_binding, student_id, session_id)
    native, receipt = client.read_task(binding=binding)
    return _settle_receipt(native, receipt, True, grant, release, claim_is_current, takeover=True)


def _client(request_binding, student_id, session_id):
    return LearningCloudClient(
        os.environ.get("CPA_AGENT_CLOUD_LEARNING_ORIGIN", ""),
        os.environ.get("CPA_AGENT_CLOUD_LEARNING_TOKEN", ""),
        RequestScope(Principal(request_binding["principal_id"], student_id, request_binding["principal_source"]),
                     session_id=session_id),
        auth_epoch=request_binding["principal_auth_epoch"],
    )


def _settle_receipt(native, receipt, recovered, grant, release, claim_is_current, *, takeover=False):
    from app.services.agent_runtime.budget import (
        ContextWindowStatus, current_usage_ledger, record_model_call, require_turn_token_capacity,
    )

    ledger = current_usage_ledger()
    inp, out = grant["input"], grant["output"]
    if (not isinstance(receipt, dict) or receipt.get("grant") != task_step_budget.grant_digest(grant)
            or type(receipt.get("attempts")) is not int or receipt["attempts"] not in (0, 1)
            or receipt.get("output") != out):
        raise CloudTaskOutcomeUnknown("candidate_task_receipt_unknown")
    estimate = receipt.get("estimate")
    stop = receipt.get("stop")
    phase_receipt = {**{k: v for k, v in ledger["candidate_step"].items() if k != "grant"},
        "thread_id": native["thread_id"], "turn_id": native["turn_id"],
        "attempts": receipt["attempts"], "input_cap_tokens": inp,
        "requested_output_tokens": out, "readback": recovered,
        **({"takeover": True} if takeover else {}),
    }
    if type(estimate) is int and 0 < estimate <= 3_000_000:
        phase_receipt["estimated_input_tokens"] = estimate
    ledger["candidate_step"] = phase_receipt
    if receipt["attempts"] == 0:
        if (stop == "turn_token_cap_exceeded" and type(estimate) is int
                and (estimate > inp or estimate + out > grant["total"])):
            ledger["stop_reason"] = stop
            ledger["budget_stop"] = {"reason": stop, "estimated_input_tokens": estimate,
                                     "requested_output_tokens": out, "limit_tokens": grant["total"]}
            raise RuntimeError(stop)
        raise CloudPilotUnavailable("候选步骤未取得可用的模型预检")
    if type(estimate) is not int or not 0 < estimate <= inp or estimate + out > grant["total"]:
        raise CloudTaskOutcomeUnknown("candidate_task_receipt_unknown")
    require_turn_token_capacity(out, estimated_input_tokens=estimate)
    observed = receipt.get("usage")
    native_usage = native.get("usage")
    usage_keys = ("prompt_tokens", "completion_tokens", "total_tokens")
    if (not isinstance(observed, dict) or set(observed) != set(usage_keys)
            or not all(type(observed[key]) is int and observed[key] >= 0 for key in usage_keys)
            or not isinstance(native_usage, dict) or native_usage.get("authoritative") is not True
            or any(native_usage.get(k) != observed[k] for k in usage_keys)):
        observed = None
    finish = receipt.get("finish")
    record_model_call(
        provider=release["provider"], model=release["model"], stage="agent_cloud_task_step",
        usage=observed, preflight=ContextWindowStatus(
            release["provider"], release["model"], release["window"], inp, estimate, inp - estimate,
            out, True, "shared_text_estimate", "native_bound_estimate"),
        finish_reason=finish if finish in ("length", "stop") else "provider_error",
    )
    if observed is None:
        raise CloudTaskOutcomeUnknown("turn_token_usage_unverified")
    if (observed["prompt_tokens"] > inp or observed["completion_tokens"] > out
            or observed["total_tokens"] > grant["total"]):
        ledger["stop_reason"] = "turn_token_cap_exceeded"
        raise RuntimeError("turn_token_cap_exceeded")
    if (stop is not None or finish != "stop" or native.get("status") != "completed"
            or native.get("steps") != 1 or native.get("notices") or native.get("tool_calls")
            or not str(native.get("reply") or "").strip()):
        raise RuntimeError("model_output_truncated" if finish == "length" else "task_model_result_incomplete")
    if not claim_is_current():
        from app.services.agent_runtime.agent_run_store import AgentRunConflict

        raise AgentRunConflict("worker claim or account auth epoch changed during candidate step")
    return {"reply": native["reply"], "skill_versions": [], "verified_facts": [], "tool_calls": [],
            "candidate_step": phase_receipt}
