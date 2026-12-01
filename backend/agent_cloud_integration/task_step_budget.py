"""One native, text-only model call granted by the durable CPA worker."""

from contextvars import ContextVar
from dataclasses import replace
from hashlib import sha256
import json
import re
from contextlib import aclosing

APP_ID = "cpa_bounded_task_step"
BODY_FIELD = "cpa_task_step_budget"
MESSAGES_FIELD = "cpa_task_document_messages"
HISTORY_FIELD = "cpa_ask_history_messages"
FORMAT_FIELD = "cpa_structured_response_format"
RECEIPT_HEADER = "x-cpa-task-step-receipt"
RECEIPT_KIND = "cpa_task_step_budget_receipt"
ACTIVE = ContextVar("cpa_task_step_budget", default=None)
_USAGE = ("prompt_tokens", "completion_tokens", "total_tokens")


def grant_digest(grant):
    return sha256(json.dumps(grant, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def phase_key(run_id, revision, plan_version, step_index):
    return sha256(f"{run_id}:{revision}:{plan_version}:{step_index}".encode()).hexdigest()


def validate_binding(binding, *, phase):
    if (not isinstance(binding, dict) or set(binding) != {"thread_id", "phase", "grant_sha256", "grant"}
            or not isinstance(binding["thread_id"], str)
            or not re.fullmatch(r"thr_[a-f0-9]{16}", binding["thread_id"])
            or binding["phase"] != phase or validate_grant(binding["grant"])["phase"] != phase
            or binding["grant_sha256"] != grant_digest(binding["grant"])):
        raise ValueError("invalid task step readback binding")
    return binding


def validate_grant(value):
    caps = {"input": 1_000_000, "output": 2048, "total": 3_000_000}
    keys = {*caps, "phase", "model", "tokenizer"}
    digests = ("document_sha256", "history_sha256")
    lookup_keys = keys | {"history_sha256", "lookup_sha256", "model_calls"}
    learning_keys = keys | {"history_sha256", "learning_sha256", "model_calls", "remaining_input", "remaining_output"}
    structured_keys = keys | {"history_sha256", "format_sha256", "temperature"}
    if (not isinstance(value, dict)
            or set(value) not in (keys, *(keys | {d} for d in digests), lookup_keys, learning_keys, structured_keys)
            or any(type(value[k]) is not int or not 1 <= value[k] <= cap for k, cap in caps.items())
            or not isinstance(value["phase"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["phase"])
            or not isinstance(value["model"], str) or not re.fullmatch(r"[\w./:-]{1,128}", value["model"], re.ASCII)
            or value["tokenizer"] not in ("utf8_bytes_conservative", "tiktoken")):
        raise ValueError("invalid task model grant")
    for field in (*digests, "lookup_sha256", "learning_sha256", "format_sha256"):
        if field in value and (not isinstance(value[field], str)
                               or not re.fullmatch(r"[0-9a-f]{64}", value[field])):
            raise ValueError("invalid host message digest")
    if "model_calls" in value and (type(value["model_calls"]) is not int or not 2 <= value["model_calls"] <= 4):
        raise ValueError("invalid history model-call grant")
    if "learning_sha256" in value and any(
        type(value[k]) is not int or not 1 <= value[k] <= 3_000_000
        for k in ("remaining_input", "remaining_output")
    ):
        raise ValueError("invalid remaining task learning budgets")
    if "format_sha256" in value and (type(value["temperature"]) not in (int, float)
                                      or not 0 <= value["temperature"] <= 1):
        raise ValueError("invalid structured model temperature")
    return value


def _message_digest(messages, *, min_count, max_count, roles):
    if (not isinstance(messages, list) or not min_count <= len(messages) <= max_count
            or any(not isinstance(row, dict) or set(row) != {"role", "content"}
                   or row["role"] not in (("system",) if i == 0 else roles)
                   or not isinstance(row["content"], str) or not row["content"]
                   for i, row in enumerate(messages))
            or messages[-1]["role"] != "user"):
        raise ValueError("invalid host model messages")
    raw = json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(raw) > 32_768:
        raise ValueError("host model messages exceed bound")
    return sha256(raw).hexdigest()


def document_digest(messages):
    return _message_digest(messages, min_count=3, max_count=259, roles=("user",))


def history_digest(messages):
    return _message_digest(messages, min_count=2, max_count=18, roles=("user", "assistant"))


def format_payload(response_format):
    """Canonicalize a host-provided strict schema, never a client format."""
    if (not isinstance(response_format, dict) or set(response_format) != {"type", "json_schema"}
            or response_format["type"] != "json_schema"):
        raise ValueError("expected a strict structured format")
    spec = response_format["json_schema"]
    if (not isinstance(spec, dict) or set(spec) != {"name", "strict", "schema"}
            or spec["strict"] is not True or not isinstance(spec["name"], str)
            or not re.fullmatch(r"[A-Za-z0-9_]{1,64}", spec["name"])
            or not isinstance(spec["schema"], dict) or spec["schema"].get("type") != "object"):
        raise ValueError("invalid structured schema")
    packed = json.dumps(response_format, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(packed.encode("utf-8")) > 8192:
        raise ValueError("structured schema exceeds bound")
    return packed


class ModelCall:
    def __init__(self, grant):
        self.grant = validate_grant(grant)
        self.attempts = 0
        self.estimate = None
        self.usage = None
        self.finish = None
        self.stop = None
        self.messages = None
        self.lookup_snapshot = None
        self.lookup_calls = []
        self.learning = None
        self.learning_pages = []
        self.response_format = None

    def bind_messages(self, document, history):
        if document is None and history is None and not ({"document_sha256", "history_sha256"} & self.grant.keys()):
            return
        if history is None and "document_sha256" in self.grant and document_digest(document) == self.grant["document_sha256"]:
            self.messages = document
        elif document is None and "history_sha256" in self.grant and history_digest(history) == self.grant["history_sha256"]:
            self.messages = history
        else:
            raise ValueError("host messages do not match grant")

    def receipt(self):
        return {
            "grant": grant_digest(self.grant), "attempts": self.attempts,
            "estimate": self.estimate, "output": self.grant["output"],
            "usage": self.usage, "finish": self.finish, "stop": self.stop,
            **({"lookup_calls": self.lookup_calls} if self.read_tool_name() else {}),
        }

    def bind_lookup(self, snapshot):
        from .ask_history import snapshot_digest

        digest = self.grant.get("lookup_sha256")
        if digest is None and snapshot is None:
            return
        if not digest or snapshot_digest(snapshot) != digest:
            raise ValueError("history lookup snapshot does not match grant")
        self.lookup_snapshot = snapshot

    def bind_learning(self, snapshot):
        from .task_learning import snapshot_digest

        expected = self.grant.get("learning_sha256")
        if expected is None and snapshot is None:
            return
        if expected is None or snapshot_digest(snapshot) != expected:
            raise ValueError("learning snapshot does not match grant")
        self.learning = snapshot

    def read_tool_name(self):
        if self.learning is not None:
            from .task_learning import TOOL

            return TOOL
        if self.lookup_snapshot is not None:
            from .ask_history import TOOL

            return TOOL
        return None

    def bind_format(self, response_format):
        expected = self.grant.get("format_sha256")
        if expected is None and response_format is None:
            return
        if expected is None or sha256(format_payload(response_format).encode()).hexdigest() != expected:
            raise ValueError("structured response schema does not match grant")
        self.response_format = response_format

    def refuse(self, code):
        self.stop = code
        raise RuntimeError(code)


def persist_receipt(store, result, source):
    """Append a host receipt after the native terminal event, before replying."""
    from contracts import EventType, ItemEvent, ItemType

    if not result.events or result.events[-1].event_type not in {
        EventType.TURN_COMPLETED, EventType.TURN_FAILED, EventType.TURN_CANCELLED,
    }:
        return None
    receipt = source.receipt()
    store.append_event(ItemEvent(
        seq=store.next_event_seq(result.thread_id), thread_id=result.thread_id, turn_id=result.turn_id,
        event_type=EventType.ITEM_COMPLETED, item_type=ItemType.NOTICE,
        payload={"kind": RECEIPT_KIND, "phase": source.grant["phase"], "receipt": receipt},
    ))
    return receipt


def load_receipt(store, *, actor, thread_id, phase):
    """Read the exact owner/thread/phase, never run a model or recover by text."""
    from contracts import EventType, ItemType
    from services.governance import fold_events_to_public_turn

    if not isinstance(phase, str) or not re.fullmatch(r"[0-9a-f]{64}", phase):
        return None
    thread = store.get_thread(actor, thread_id)
    if thread is None or thread.app_id != APP_ID:
        return None
    turn = store.get_turn_by_idempotency_key(actor, thread_id, "cpa-task-" + phase)
    if turn is None or turn.app_id != APP_ID:
        return None
    events = store.list_events(actor, thread_id, turn_id=turn.turn_id)
    if len(events) < 2:
        return None
    marker, terminal = events[-1], events[-2]
    if (marker.item_type != ItemType.NOTICE or marker.event_type != EventType.ITEM_COMPLETED
            or marker.payload.get("kind") != RECEIPT_KIND or marker.payload.get("phase") != phase
            or not isinstance(marker.payload.get("receipt"), dict)
            or terminal.event_type not in {EventType.TURN_COMPLETED, EventType.TURN_FAILED, EventType.TURN_CANCELLED}):
        return None
    result = fold_events_to_public_turn(thread_id=thread_id, turn_id=turn.turn_id, events=events[:-1])
    if result.status != turn.status:
        return None
    return result, marker.payload["receipt"]


class BudgetedTaskModelProvider:
    """Use the native provider once, after estimating the exact submitted messages."""

    def __init__(self, inner):
        self._inner = inner

    @property
    def default_model(self):
        return self._inner.default_model

    @property
    def supports_image_input(self):
        return False

    async def stream_chat(self, *, messages, tools, model=None, max_tokens=None):
        from cpa_platform.model_input_estimate import estimate_chat_tokens

        bound = ACTIVE.get()
        if bound is None:
            raise RuntimeError("task_model_grant_missing")
        call = bound[2]
        grant = call.grant
        if call.read_tool_name():
            async for chunk in self._stream_lookup(call, messages=messages, tools=tools, model=model):
                yield chunk
            return
        if call.attempts or call.stop or tools or (model or self.default_model) != grant["model"]:
            call.refuse("task_model_grant_mismatch")
        options = {}
        if call.response_format is not None:
            messages_with_format = [
                *messages, {"role": "system", "content": format_payload(call.response_format)},
            ]
            options = {"response_format": call.response_format, "temperature": grant["temperature"]}
        else:
            messages_with_format = messages
        estimate, _ = estimate_chat_tokens(messages_with_format, model=grant["model"], tokenizer=grant["tokenizer"])
        call.estimate = estimate
        if estimate is None:
            call.refuse("task_model_estimate_unavailable")
        if estimate > grant["input"] or estimate + grant["output"] > grant["total"]:
            call.refuse("turn_token_cap_exceeded")

        call.attempts += 1
        try:
            async with aclosing(self._inner.stream_chat(
                messages=messages, tools=[], model=grant["model"], max_tokens=grant["output"], **options,
            )) as stream:
                async for chunk in stream:
                    if chunk.kind == "usage" and chunk.usage and chunk.usage.authoritative:
                        usage = {k: getattr(chunk.usage, k) for k in _USAGE}
                        if call.usage is not None or not all(type(v) is int and v >= 0 for v in usage.values()):
                            call.refuse("turn_token_usage_unverified")
                        if (usage["prompt_tokens"] <= 0 or usage["total_tokens"] <= 0
                                or usage["total_tokens"] < usage["prompt_tokens"] + usage["completion_tokens"]):
                            call.refuse("turn_token_usage_unverified")
                        call.usage = usage
                    elif chunk.kind == "done":
                        call.finish = chunk.finish_reason
                    yield chunk
        except Exception:
            call.stop = call.stop or "turn_token_usage_unverified"
            raise RuntimeError(call.stop) from None
        if call.usage is None:
            call.refuse("turn_token_usage_unverified")
        if call.finish == "length":
            call.refuse("model_output_truncated")
        if (call.usage["prompt_tokens"] > grant["input"]
                or call.usage["completion_tokens"] > grant["output"]
                or call.usage["total_tokens"] > grant["total"]):
            call.refuse("turn_token_cap_exceeded")
        if call.finish != "stop":
            call.refuse("task_model_result_incomplete")

    async def _stream_lookup(self, call, *, messages, tools, model):
        from cpa_platform.model_input_estimate import estimate_chat_tokens

        grant = call.grant
        selected = call.read_tool_name()
        if (call.stop or call.attempts >= grant["model_calls"] or (model or self.default_model) != grant["model"]
                or [spec.name for spec in tools] not in ([], [selected])):
            call.refuse("task_model_grant_mismatch")
        if call.attempts + 1 == grant["model_calls"]:
            tools = []  # The final granted provider call is answer-only.
        estimates = [{**m, "content": m.get("content") or ""} for m in messages]
        if tools:
            estimates.append({"role": "system", "content": json.dumps(
                [spec.to_openai_tool() for spec in tools], ensure_ascii=False, separators=(",", ":"),
            )})
        estimate, _ = estimate_chat_tokens(estimates, model=grant["model"], tokenizer=grant["tokenizer"])
        used = sum(item["usage"]["total_tokens"] for item in call.lookup_calls)
        if call.learning is not None:
            input_used = sum(item["usage"]["prompt_tokens"] for item in call.lookup_calls)
            output_used = sum(item["usage"]["completion_tokens"] for item in call.lookup_calls)
        else:
            input_used = output_used = 0
        if estimate is None:
            call.refuse("task_model_estimate_unavailable")
        if (estimate > grant["input"] or used + estimate + grant["output"] > grant["total"]
                or input_used + estimate > grant.get("remaining_input", grant["total"])
                or output_used + grant["output"] > grant.get("remaining_output", grant["total"])):
            call.refuse("turn_token_cap_exceeded")
        usage = finish = None
        tool_count = 0
        call.attempts += 1
        try:
            async with aclosing(self._inner.stream_chat(
                messages=messages, tools=tools, model=grant["model"], max_tokens=grant["output"],
            )) as stream:
                async for chunk in stream:
                    if chunk.kind == "tool_call":
                        tool_count += 1
                        if (not tools or tool_count > 1 or chunk.tool_call is None
                                or chunk.tool_call.tool_name != selected):
                            call.refuse("task_model_grant_mismatch")
                    elif chunk.kind == "usage" and chunk.usage and chunk.usage.authoritative:
                        if usage is not None:
                            call.refuse("turn_token_usage_unverified")
                        usage = {key: getattr(chunk.usage, key) for key in _USAGE}
                    elif chunk.kind == "done":
                        finish = chunk.finish_reason
                    yield chunk
        except Exception:
            call.stop = call.stop or "turn_token_usage_unverified"
            raise RuntimeError(call.stop) from None
        if (usage is None or any(type(v) is not int or v < 0 for v in usage.values())
                or usage["prompt_tokens"] <= 0
                or usage["total_tokens"] < usage["prompt_tokens"] + usage["completion_tokens"]):
            call.refuse("turn_token_usage_unverified")
        call.lookup_calls.append({"estimate": estimate, "usage": usage, "finish": finish})
        if (usage["prompt_tokens"] > grant["input"] or usage["completion_tokens"] > grant["output"]
                or used + usage["total_tokens"] > grant["total"]
                or input_used + usage["prompt_tokens"] > grant.get("remaining_input", grant["total"])
                or output_used + usage["completion_tokens"] > grant.get("remaining_output", grant["total"])):
            call.refuse("turn_token_cap_exceeded")
        if finish != ("tool_calls" if tool_count else "stop"):
            call.refuse("model_output_truncated" if finish == "length" else "task_model_result_incomplete")


class BoundHostPrompt:
    """Use the existing host-assembled roles through the native model hook."""

    name = "cpa_bound_host_prompt"

    def setup(self, registrar):
        async def before_model(ctx, next_handler):
            bound = ACTIVE.get()
            if bound is None or (ctx.actor.owner_key, ctx.thread_id) != bound[:2]:
                raise RuntimeError("task_model_grant_missing")
            call = bound[2]
            if ctx.step == 1 and call.messages is not None:
                ctx = replace(ctx, messages=call.messages)
            ctx = replace(ctx, tools=[spec for spec in ctx.tools if spec.name == call.read_tool_name()])
            return await next_handler(ctx)

        registrar.on_before_model(before_model)

        def verify_learning_coverage(ctx):
            from .task_learning import PAGE_SIZE, TOOL

            bound = ACTIVE.get()
            if bound is None or (ctx.actor.owner_key, ctx.thread_id) != bound[:2] or bound[2].learning is None:
                return None
            call = bound[2]
            offset = len(call.learning_pages) * PAGE_SIZE
            if offset < len(call.learning["rows"]):
                return f"已记录的学习进度还没读完。必须继续调用 {TOOL}，offset={offset} 后再答。"
            return None

        registrar.on_turn_stopping(verify_learning_coverage)

def create_runtime(data_dir, *, enable_history_lookup=False, enable_learning_task=False):
    from contracts import PermissionMode
    from runtime import AgentCloudRuntime, AgentProfile
    from services.model import ModelConfig, OpenAICompatibleProvider

    profile = AgentProfile(
        app_id=APP_ID, default_permission_mode=PermissionMode.READONLY,
        system_prompt=("仅用本轮用户明确提供的信息和一般知识执行已授权的答复步骤。"
                       "不读取资料、不调用工具、不声称执行了写入；直接完成用户要求的简短交付。"),
    )
    model = BudgetedTaskModelProvider(OpenAICompatibleProvider(ModelConfig.from_env(), max_retries=0))
    runtime = AgentCloudRuntime.create(
        data_dir=data_dir, model=model, profiles=[profile], plugins=[BoundHostPrompt()],
        enable_model_retry=False,
        use_llm_compaction=False, enable_background_reflection=False, enable_scheduler=False,
    )
    for spec in runtime.tools.list_specs():
        runtime.tools.unregister(spec.name)
    if enable_history_lookup:
        from .ask_history import install_tool

        install_tool(runtime.tools)
    if enable_learning_task:
        from .task_learning import install_tool

        install_tool(runtime.tools)
    return runtime
