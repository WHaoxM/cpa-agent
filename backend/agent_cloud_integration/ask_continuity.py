"""Pilot the plain Ask model call, not the owner session or its history."""

import hashlib

from cpa_platform.redaction import redact_text

from . import task_step_budget
from .flask_ask import candidate_account_authority
from .task_worker import _model_release, _settle_receipt
from .transport import CloudPilotUnavailable


class AskModelCall:
    """Per-request adapter for the final, no-tool branch of the host Ask pipeline."""

    def __init__(self, client, *, lease):
        self.client = client
        self.lease = lease
        self.used = False

    def __call__(self, *, messages, max_tokens):
        from app.services.agent_runtime.budget import current_usage_ledger, require_turn_token_capacity

        ledger = current_usage_ledger()
        if (ledger is None or ledger["model_calls_reserved"] or self.used):
            return None
        projection = [{"role": m["role"], "content": redact_text(m["content"], max_len=None)} for m in messages]
        try:
            history_sha = task_step_budget.history_digest(projection)
        except ValueError:
            return None  # The existing assembler and provider remain responsible outside the pilot.
        release = _model_release()
        out = min(max_tokens, release.get("model_output_cap") or max_tokens)
        inp = min(release["window"] - out - 256, release.get("model_input_cap") or release["window"])
        require_turn_token_capacity(0)
        calls = ledger["calls"]
        if ledger["model_calls_used_before"] + len(calls) >= ledger["model_call_cap"]:
            require_turn_token_capacity(1)  # Deny before opening a candidate thread.
        total = ledger["turn_token_cap"] - sum(call["usage"]["total_tokens"] for call in calls)
        if total <= 0:
            require_turn_token_capacity(1)
        phase = hashlib.sha256(("ask:" + ledger["usage_turn_id"]).encode()).hexdigest()
        grant = task_step_budget.validate_grant({
            "phase": phase, "input": inp, "output": out, "total": total,
            "model": release["model"], "tokenizer": release["tokenizer"], "history_sha256": history_sha,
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
                bind_dispatch=bind, history_messages=projection,
            )
            self.lease.assert_held()
            result = _settle_receipt(native, receipt, recovered, grant, release,
                                     lambda: True, model_stage="agent_cloud_ask_model")
        except RuntimeError as error:
            raise CloudPilotUnavailable("候选答复未完成验证；请返回原会话确认或重试。") from error
        return result["reply"]
