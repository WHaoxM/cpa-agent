"""Run the already reserved follow-up classifier without authorizing its outcome."""

from contextlib import nullcontext
from hashlib import sha256
import os

from flask_login import current_user

from cpa_platform.redaction import redact_text

from . import task_step_budget
from .flask_ask import candidate_account_authority
from .task_worker import _model_release, _settle_receipt
from .transport import LearningCloudClient


def candidate_for_followup(scope, *, contract, operation, usage):
    if (os.environ.get("CPA_AGENT_CLOUD_FOLLOWUP") != "true"
            or scope.student_id != os.environ.get("CPA_AGENT_CLOUD_TASK_STUDENT")
            or scope.principal.source != "account"
            or not current_user.is_authenticated or current_user.id != scope.student_id
            or current_user.row["role"] != "student"):
        return None
    client = LearningCloudClient(
        os.environ.get("CPA_AGENT_CLOUD_LEARNING_ORIGIN", ""),
        os.environ.get("CPA_AGENT_CLOUD_LEARNING_TOKEN", ""), scope,
        auth_epoch=current_user.row.get("auth_epoch"),
    )
    return ReservedFollowup(client, contract, operation, usage)


class ReservedFollowup:
    def __init__(self, client, contract, operation, usage):
        self.client = client
        self.contract = contract
        self.operation = operation
        self.usage = usage
        self.used = False

    def publication(self):
        return candidate_account_authority(self.client, settle=True) if self.used else nullcontext()

    def __call__(self, *, messages, temperature, max_tokens, model_override, response_format):
        from app.services.agent_runtime.budget import current_usage_ledger, require_turn_token_capacity

        release = _model_release()
        if model_override != release["model"]:
            return None  # Keep the selected legacy model, not another candidate provider.
        if any(redact_text(row["content"], max_len=None) != row["content"] for row in messages):
            return None  # Never replace a verbatim contract field with a redacted replica.
        try:
            history_sha = task_step_budget.history_digest(messages)
            schema_sha = sha256(task_step_budget.format_payload(response_format).encode()).hexdigest()
        except ValueError:
            return None
        ledger = current_usage_ledger()
        if ledger is None or self.used:
            raise RuntimeError("followup_model_grant_missing")
        require_turn_token_capacity(0)
        if ledger["model_calls_used_before"] + len(ledger["calls"]) >= ledger["model_call_cap"]:
            require_turn_token_capacity(1)
        b = self.contract.budget
        out = min(max_tokens, b.max_call_output_tokens, b.max_output_tokens - self.usage["output_tokens"],
                  release.get("model_output_cap") or max_tokens)
        inp = min(b.max_call_input_tokens, b.max_input_tokens - self.usage["input_tokens"],
                  release["window"] - out - 256, release.get("model_input_cap") or release["window"])
        phase = sha256((
            f"followup:{self.contract.task_id}:{self.contract.revision}:"
            + self.operation["_operation_key_sha256"]
        ).encode()).hexdigest()
        grant = task_step_budget.validate_grant({
            "phase": phase, "input": inp, "output": out, "total": ledger["turn_token_cap"],
            "model": release["model"], "tokenizer": release["tokenizer"],
            "history_sha256": history_sha, "format_sha256": schema_sha, "temperature": temperature,
        })
        with candidate_account_authority(self.client):
            pass

        def bind(binding):
            self.used = True
            ledger["candidate_step"] = binding

        native, receipt, recovered = self.client.execute_task(
            message="分类当前任务跟进请求", grant=grant, bind_dispatch=bind,
            history_messages=messages, response_format=response_format,
        )
        return _settle_receipt(
            native, receipt, recovered, grant, release, lambda: True,
            model_stage="agent_cloud_task_followup",
        )["reply"]
