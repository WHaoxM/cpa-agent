"""Host adapter between the already claimed CPA step and one native model turn."""

import hashlib
import os
from pathlib import Path
import re

from cpa_platform.auth_context import Principal, RequestScope
from cpa_platform.redaction import redact_text

from . import task_step_budget
from .transport import CloudPilotUnavailable, CloudTaskOutcomeUnknown, LearningCloudClient


DOCUMENT_RELEASE = "cloud_document_step"
DOCUMENT_MAX_SOURCE_BYTES = 64 * 1024


def _is_pilot(student_id, capability):
    return (os.environ.get("CPA_AGENT_CLOUD_TASK_ONLY") == "true"
            and student_id == os.environ.get("CPA_AGENT_CLOUD_TASK_STUDENT")
            and getattr(capability, "execution_pipeline", None) == "student_task_v1")


def release_for_step(student_id, capability, steps, *, no_read_goal):
    if (not _is_pilot(student_id, capability)
            or len(steps) != 1 or steps[0]["role"] != "qa"
            or steps[0]["goal"] != no_read_goal or steps[0]["skill_ids"]):
        return None
    return _model_release()


def document_release(student_id, capability):
    if (_is_pilot(student_id, capability)
            and os.environ.get("CPA_AGENT_CLOUD_TASK_DOCUMENTS") == "true"):
        return _model_release()
    return None


def document_source(snapshot, *, student_id, session_id, run_id, mysql):
    """Read only host metadata. The existing task still checks and reads the document."""
    from app.services.agent_runtime.media.file_store import get_agent_file_service
    from app.services.agent_runtime.task_context import TaskContextStore

    context = TaskContextStore(mysql).read(session_id, student_id)
    if (context.get("active_run_id") != run_id
            or context.get("revision") != (snapshot.get("task_context_version") or 0) + 1):
        return None
    ids = [r["file_id"] for r in context.get("focus") or [] if r.get("file_id")]
    if len(ids) != 1:
        return None
    file = get_agent_file_service().get(ids[0])
    if (file and file["student_id"] == student_id
            and file["session_id"] == session_id
            and file["status"] == "ready"
            and str(file["filename"]).lower().endswith(".txt")
            and type(file["size_bytes"]) is int and 0 < file["size_bytes"] <= DOCUMENT_MAX_SOURCE_BYTES):
        return ids[0]
    return None


def validate_document_checkpoint(checkpoint, grant):
    """A bounded host-only read receipt and the already billed routing call."""
    if (not isinstance(checkpoint, dict) or set(checkpoint) != {"version", "result", "lead_usage"}
            or type(checkpoint["version"]) is not int or checkpoint["version"] != 1
            or "document_sha256" not in grant):
        raise ValueError("invalid document checkpoint")
    result, usage = checkpoint["result"], checkpoint["lead_usage"]
    if (not isinstance(result, dict) or set(result) != {
            "agent", "goal_summary", "compared_roles", "document_action", "state", "files",
            "evidence_summary", "continuation", "document_reads", "discussion_context"}
            or result["agent"] != "resume_preparation" or result["state"] != "discussing"
            or result["document_action"] not in ("discuss", "continue", "restart")
            or result["continuation"] != []):
        raise ValueError("invalid document evidence projection")
    rows = [result[k] for k in ("files", "document_reads", "evidence_summary")]
    if not all(isinstance(items, list) and len(items) == 1 and isinstance(items[0], dict) for items in rows):
        raise ValueError("invalid document coverage")
    file, read, evidence = (items[0] for items in rows)
    if (set(file) != {"file_id", "name"} or not re.fullmatch(r"file_[A-Za-z0-9]+", str(file["file_id"]))
            or not isinstance(file["name"], str) or not file["name"].lower().endswith(".txt")
            or set(read) != {"file_id", "version", "window_start", "next_offset", "complete"}
            or read["file_id"] != file["file_id"] or not re.fullmatch(r"[a-f0-9]{64}", str(read["version"]))
            or read["window_start"] != 0 or read["complete"] is not True
            or type(read["next_offset"]) is not int or not 1 <= read["next_offset"] <= 4000
            or evidence != {"name": file["name"], "status": "read", "coverage": "本次全文",
                            "provenance": "student_submitted_unverified"}):
        raise ValueError("invalid document read proof")
    if (not isinstance(usage, dict) or usage.get("status") != "observed"
            or usage.get("call_count") != 1 or not isinstance(usage.get("calls"), list)
            or len(usage["calls"]) != 1 or not isinstance(usage["calls"][0], dict)
            or not isinstance(usage["calls"][0].get("usage"), dict)):
        raise ValueError("document lead usage unverified")
    tokens = usage["calls"][0]["usage"]
    if (set(tokens) != {"prompt_tokens", "completion_tokens", "total_tokens"}
            or any(type(value) is not int or value < 0 for value in tokens.values())
            or tokens["total_tokens"] < tokens["prompt_tokens"] + tokens["completion_tokens"]
            or tokens["total_tokens"] != usage.get("reported_total_tokens")
            or tokens["total_tokens"] + grant["total"] != usage.get("turn_token_cap")):
        raise ValueError("document grant does not match original usage")
    discussion = result["discussion_context"]
    if (not isinstance(discussion, dict)
            or not re.fullmatch(r"[a-f0-9]{64}", str(discussion.get("source_digest", "")))
            or discussion.get("answer_validation_retries") != 0):
        raise ValueError("invalid original discussion proof")
    return checkpoint


def document_checkpoint_is_current(checkpoint, snapshot, *, student_id, session_id, run_id, mysql):
    from app.services.agent_runtime.media.document_access import assert_document_access, read_window
    from app.services.agent_runtime.media.file_store import get_agent_file_service
    from app.services.agent_runtime.student_task import _student_discussion, document_read_version
    from app.services.agent_runtime.task_context import digest

    result = checkpoint["result"]
    proof = result["document_reads"][0]
    fid = document_source(snapshot, student_id=student_id, session_id=session_id, run_id=run_id, mysql=mysql)
    if fid != proof["file_id"]:
        return False
    try:
        assert_document_access(fid, student_id=student_id, session_id=session_id)
    except PermissionError:
        return False
    meta = get_agent_file_service().get(fid)
    window = read_window(fid, offset=0, max_chars=4000)
    discussion = _student_discussion(mysql, session_id, student_id)
    return bool(meta and window.complete and window.filename == result["files"][0]["name"]
                and len(window.text) == proof["next_offset"]
                and document_read_version(meta, window.text) == proof["version"]
                and digest(discussion["messages"]) == result["discussion_context"]["source_digest"])


def restore_document_lead(checkpoint, ledger):
    # Projected call metadata is authoritative; content or tool input was
    # never checkpointed. Charge this prefix before validating the readback.
    lead = checkpoint["lead_usage"]["calls"][0]
    ledger["calls"].append({**lead, "preflight": {"reason": lead["preflight_reason"]}})


def bind_document_model(packet, *, execute, source_is_current):
    if getattr(packet, "capability_id", None) != "student-task-resume":
        return None

    def model_call(*, messages, max_tokens):
        from app.services.agent_runtime.budget import current_usage_ledger

        if current_usage_ledger().get("candidate_step"):
            # A delivery repair is not authority to dispatch a second model.
            raise RuntimeError("task_answer_validation_failed")
        if not source_is_current():
            raise RuntimeError("task_document_source_changed")
        projection = [{"role": m["role"], "content": redact_text(m["content"], max_len=None)} for m in messages]
        try:
            task_step_budget.document_digest(projection)
        except ValueError:
            return None  # Outside pilot bounds; the existing model sees the original messages.
        return execute(message=redact_text(packet.user_utterance, max_len=None),
                       document_messages=projection, output_token_cap=max_tokens)

    return model_call


def _model_release():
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
                 claim_is_current, bind_dispatch, document_messages=None, output_token_cap=2048):
    from app.services.agent_runtime.budget import current_usage_ledger, require_turn_token_capacity

    ledger = current_usage_ledger()
    if (ledger is None or not contract or (contract.reads or contract.writes)
            or not task_usage or task_usage.get("verified") is not True):
        raise CloudPilotUnavailable("当前任务没有可核验的只读预算")
    budget = contract.budget
    total = ledger["turn_token_cap"]
    used_input = task_usage["input_tokens"]
    used_output = task_usage["output_tokens"]
    calls = ledger["calls"]
    if task_usage["model_calls"] + len(calls) >= budget.max_model_calls:
        require_turn_token_capacity(1)  # canonical pre-dispatch denial
        raise RuntimeError("task_model_grant_mismatch")
    if document_messages is not None:
        require_turn_token_capacity(0)
        for call in calls:
            observed = call["usage"]
            used_input += observed["prompt_tokens"]
            used_output += observed["completion_tokens"]
            total -= observed["total_tokens"]
    out = min(output_token_cap, budget.max_call_output_tokens, budget.max_output_tokens - used_output,
              release.get("model_output_cap") or output_token_cap)
    inp = min(budget.max_call_input_tokens, budget.max_input_tokens - used_input,
              release["window"] - out - 256, release.get("model_input_cap") or release["window"])
    if out <= 0 or inp <= 0 or total <= 0:
        raise RuntimeError("turn_token_cap_exceeded")
    phase = task_step_budget.phase_key(run_id, contract.revision, plan_version, step_index)
    grant = task_step_budget.validate_grant({
        "phase": phase, "input": inp, "output": out, "total": total,
        "model": release["model"], "tokenizer": release["tokenizer"],
        **({"document_sha256": task_step_budget.document_digest(document_messages)}
           if document_messages is not None else {}),
    })
    if not claim_is_current():
        from app.services.agent_runtime.agent_run_store import AgentRunConflict

        raise AgentRunConflict("worker claim or account auth epoch changed before candidate dispatch")
    client = _client(request_binding, student_id, session_id)

    def remember(binding):
        bind_dispatch(binding)
        ledger["candidate_step"] = binding

    native, receipt, recovered = client.execute_task(
        message=message, grant=grant, bind_dispatch=remember, document_messages=document_messages,
    )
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


def _settle_receipt(native, receipt, recovered, grant, release, claim_is_current, *,
                    takeover=False, model_stage="agent_cloud_task_step"):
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
        provider=release["provider"], model=release["model"], stage=model_stage,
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
