"""Egress redaction and single-source-of-truth PublicTurn folding from ItemEvent streams."""

from __future__ import annotations

import re
from typing import Sequence

from contracts import EventType, ItemEvent, ItemType, PublicTurn, TokenUsage, TurnStatus

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CN_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_API_KEY_RE = re.compile(r"\b(sk-[A-Za-z0-9]{8})[A-Za-z0-9_-]{8,}\b")


def redact_sensitive_text(text: str) -> str:
    """Last-line egress masking for secrets and contact PII."""
    out = _API_KEY_RE.sub(r"\1***", text)
    out = _EMAIL_RE.sub("[redacted-email]", out)
    out = _CN_PHONE_RE.sub(r"\1****\2", out)
    return out


def fold_events_to_public_turn(
    *,
    thread_id: str,
    turn_id: str,
    events: Sequence[ItemEvent],
    default_status: TurnStatus = TurnStatus.RUNNING,
) -> PublicTurn:
    """Fold ordered ItemEvent stream into the single authoritative PublicTurn view."""
    reply_parts: list[str] = []
    reasoning_parts: list[str] = []
    tool_calls: list[dict[str, object]] = []
    cards: list[dict[str, object]] = []
    notices: list[dict[str, object]] = []
    pending_approval: dict[str, object] | None = None
    pending_input: dict[str, object] | None = None
    status = default_status
    usage = TokenUsage()
    steps = 0
    error: str | None = None

    for ev in events:
        if ev.event_type == EventType.ITEM_DELTA:
            if ev.item_type == ItemType.MESSAGE and ev.delta:
                reply_parts.append(ev.delta)
            elif ev.item_type == ItemType.REASONING_SUMMARY and ev.delta:
                reasoning_parts.append(ev.delta)
        elif ev.event_type == EventType.ITEM_COMPLETED:
            if ev.item_type == ItemType.TOOL_CALL:
                tool_calls.append(dict(ev.payload))
            elif ev.item_type == ItemType.UI_CARD:
                cards.append(dict(ev.payload))
            elif ev.item_type == ItemType.NOTICE:
                notices.append(dict(ev.payload))
        elif ev.event_type == EventType.APPROVAL_REQUIRED:
            pending_approval = dict(ev.payload)
            status = TurnStatus.AWAITING_APPROVAL
        elif ev.event_type == EventType.APPROVAL_RESOLVED:
            pending_approval = None
            status = TurnStatus.RUNNING
        elif ev.event_type == EventType.INPUT_REQUIRED:
            pending_input = dict(ev.payload)
            status = TurnStatus.AWAITING_INPUT
        elif ev.event_type == EventType.INPUT_RESOLVED:
            pending_input = None
            status = TurnStatus.RUNNING
        elif ev.event_type == EventType.COMPACTION_APPLIED:
            notices.append({"kind": "compaction", **ev.payload})
        elif ev.event_type == EventType.TURN_COMPLETED:
            status = TurnStatus(ev.payload.get("status", TurnStatus.COMPLETED.value))
            steps = int(ev.payload.get("steps", steps))
            if "usage" in ev.payload:
                usage = TokenUsage.model_validate(ev.payload["usage"])
        elif ev.event_type == EventType.TURN_FAILED:
            status = TurnStatus.FAILED
            error = str(ev.payload.get("error", "Unknown error"))
            steps = int(ev.payload.get("steps", steps))
            if "usage" in ev.payload:
                usage = TokenUsage.model_validate(ev.payload["usage"])
        elif ev.event_type == EventType.TURN_CANCELLED:
            status = TurnStatus.CANCELLED
            steps = int(ev.payload.get("steps", steps))
            if "usage" in ev.payload:
                usage = TokenUsage.model_validate(ev.payload["usage"])

    return PublicTurn(
        thread_id=thread_id,
        turn_id=turn_id,
        status=status,
        reply=redact_sensitive_text("".join(reply_parts)),
        reasoning_summary=redact_sensitive_text("".join(reasoning_parts)),
        tool_calls=tool_calls,
        cards=cards,
        pending_approval=pending_approval,
        pending_input=pending_input,
        notices=notices,
        usage=usage,
        steps=steps,
        error=error,
        events=list(events),
    )
