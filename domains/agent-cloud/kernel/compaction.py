"""Graduated 3-stage context compaction adapted from DeepSeek Harness `packages/compaction` & Codex `compact.rs`.

Stage 1 (cheap): Prune stale bulky tool-result messages in the active step window before summarizing.
Stage 2 (pairing safety): Enforce tool_call/tool_result pairing balance so no orphan tool messages exist.
Stage 3 (semantic): LLM-driven structured summary with Codex #54584 empty-summary guard + deterministic fallback.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from contracts import CompactionRecord, ContextSlotBudget, Turn, TurnStatus
from services.files import truncate_head_tail
from services.model import ModelProvider

from .context_builder import estimate_tokens

_COMPACTION_SYSTEM_PROMPT = (
    "You are compacting an ongoing agent conversation into a concise, high-signal working checkpoint.\n"
    "Preserve:\n"
    "1. User's primary goal and constraints.\n"
    "2. Explicit user corrections or rejections (NEVER drop corrections).\n"
    "3. Verified facts, file_ids, tool outputs, and decisions already made.\n"
    "4. Open questions and exact next steps.\n"
    "Be strictly factual. Do NOT invent outcomes or claim unfinished tasks are complete. Output plain markdown."
)


@dataclass(slots=True)
class ToolPruneReport:
    pruned_count: int
    chars_removed: int


def prune_stale_tool_results(
    messages: list[dict[str, Any]],
    *,
    keep_recent_tool_messages: int = 2,
    min_chars_to_prune: int = 1200,
    target_preview_bytes: int = 480,
) -> ToolPruneReport:
    """DSH compaction-tool-result-pruner: shrink older bulky role='tool' outputs in-place before full compaction."""
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_recent_tool_messages:
        return ToolPruneReport(pruned_count=0, chars_removed=0)

    prune_candidates = tool_indices[:-keep_recent_tool_messages] if keep_recent_tool_messages > 0 else tool_indices
    pruned_count = 0
    chars_removed = 0
    for idx in prune_candidates:
        content = str(messages[idx].get("content") or "")
        if len(content) < min_chars_to_prune or "[pruned stale tool output" in content:
            continue
        preview, did_cut = truncate_head_tail(
            content,
            max_tokens=160,
            max_bytes=target_preview_bytes,
            pointer_note="pruned stale tool output; re-call tool if needed",
        )
        if did_cut:
            chars_removed += max(0, len(content) - len(preview))
            messages[idx] = {**messages[idx], "content": preview}
            pruned_count += 1
    return ToolPruneReport(pruned_count=pruned_count, chars_removed=chars_removed)


def is_tool_pairing_balanced(messages: list[dict[str, Any]], cut_index: int) -> bool:
    """DSH toolPairingBalancedBefore: verify cutting at cut_index does not orphan any tool_call / tool result."""
    if cut_index <= 0 or cut_index >= len(messages):
        return True
    prefix_pending: set[str] = set()
    for msg in messages[:cut_index]:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                tc_id = tc.get("id")
                if tc_id:
                    prefix_pending.add(str(tc_id))
        elif msg.get("role") == "tool":
            tc_id = msg.get("tool_call_id")
            if tc_id:
                prefix_pending.discard(str(tc_id))
    return len(prefix_pending) == 0


def should_compact(
    *,
    estimated_tokens: int,
    last_authoritative_prompt_tokens: int,
    budget: ContextSlotBudget,
    history_turn_count: int,
    min_turns_to_compact: int = 3,
) -> tuple[bool, str]:
    """Return (should_trigger, reason) accounting for upcoming user message size (avoiding Codex #13946)."""
    if history_turn_count < min_turns_to_compact:
        return False, ""
    effective_window = max(512, budget.max_context_tokens - budget.reserve_output_tokens)
    threshold = int(effective_window * budget.compaction_trigger_ratio)

    # Check both authoritative last prompt tokens and current assembled estimate (which includes upcoming message).
    if last_authoritative_prompt_tokens > threshold:
        return (
            True,
            f"authoritative prompt_tokens={last_authoritative_prompt_tokens} exceeded threshold={threshold}",
        )
    if estimated_tokens > threshold:
        return (
            True,
            f"estimated_tokens={estimated_tokens} exceeded threshold={threshold}",
        )
    return False, ""


def compact_turns(
    *,
    thread_id: str,
    history_turns: list[Turn],
    previous_compaction: CompactionRecord | None,
    trigger_reason: str,
    preserve_tail_turns: int = 2,
    max_summary_chars: int = 3200,
) -> tuple[CompactionRecord, list[Turn]]:
    """Deterministic fallback compaction preserving verbatim user intents & outcomes."""
    eligible = [t for t in history_turns if t.status in {TurnStatus.COMPLETED, TurnStatus.PARTIAL}]
    if len(eligible) <= preserve_tail_turns:
        raise ValueError("Not enough completed turns to compact.")

    to_compact = eligible[:-preserve_tail_turns] if preserve_tail_turns > 0 else eligible
    preserved_tail = eligible[-preserve_tail_turns:] if preserve_tail_turns > 0 else []

    lines: list[str] = []
    if previous_compaction is not None and previous_compaction.summary.strip():
        lines.append("### Earlier Summary")
        lines.append(previous_compaction.summary.strip()[: max_summary_chars // 2])

    lines.append("### Compacted Turns (verbatim user intents + assistant outcomes)")
    for idx, turn in enumerate(to_compact, start=1):
        u_snippet = turn.user_message.strip().replace("\n", " ")[:220]
        a_snippet = turn.reply.strip().replace("\n", " ")[:260]
        lines.append(f"{idx}. User: {u_snippet}")
        if a_snippet:
            lines.append(f"   Assistant: {a_snippet}")

    summary = "\n".join(lines).strip()
    if len(summary) > max_summary_chars:
        marker = "\n...[older compacted summary trimmed]"
        summary = summary[: max(0, max_summary_chars - len(marker))] + marker

    record = CompactionRecord(
        compaction_id=f"cmp_{uuid.uuid4().hex[:14]}",
        thread_id=thread_id,
        summary=summary,
        compacted_message_count=len(to_compact),
        preserved_tail_count=len(preserved_tail),
        trigger_reason=trigger_reason,
    )
    return record, preserved_tail


async def compact_turns_with_llm(
    *,
    model: ModelProvider,
    thread_id: str,
    history_turns: list[Turn],
    previous_compaction: CompactionRecord | None,
    trigger_reason: str,
    preserve_tail_turns: int = 2,
    max_summary_chars: int = 3200,
) -> tuple[CompactionRecord, list[Turn], str]:
    """Attempt LLM-driven semantic compaction; validate non-empty text (Codex #54584) or fall back cleanly."""
    eligible = [t for t in history_turns if t.status in {TurnStatus.COMPLETED, TurnStatus.PARTIAL}]
    if len(eligible) <= preserve_tail_turns:
        raise ValueError("Not enough completed turns to compact.")

    to_compact = eligible[:-preserve_tail_turns] if preserve_tail_turns > 0 else eligible
    preserved_tail = eligible[-preserve_tail_turns:] if preserve_tail_turns > 0 else []

    transcript_parts: list[str] = []
    if previous_compaction is not None and previous_compaction.summary.strip():
        transcript_parts.append(f"Prior checkpoint:\n{previous_compaction.summary.strip()}")
    for idx, turn in enumerate(to_compact, start=1):
        transcript_parts.append(f"[Turn {idx}]\nUser: {turn.user_message}\nAssistant: {turn.reply}")

    messages = [
        {"role": "system", "content": _COMPACTION_SYSTEM_PROMPT},
        {"role": "user", "content": "\n\n".join(transcript_parts)},
    ]

    try:
        chunks: list[str] = []
        async for chunk in model.stream_chat(messages=messages, tools=[], max_tokens=1024):
            # Explicitly collect ONLY assistant text_delta (ignoring reasoning-only output -> avoids Codex #54584).
            if chunk.kind == "text_delta" and chunk.text:
                chunks.append(chunk.text)
        summary = "".join(chunks).strip()
        if not summary:
            raise ValueError("LLM compaction returned empty assistant summary text.")
        if len(summary) > max_summary_chars:
            summary, _ = truncate_head_tail(summary, max_tokens=max_summary_chars // 3, max_bytes=max_summary_chars)
        record = CompactionRecord(
            compaction_id=f"cmp_{uuid.uuid4().hex[:14]}",
            thread_id=thread_id,
            summary=summary,
            compacted_message_count=len(to_compact),
            preserved_tail_count=len(preserved_tail),
            trigger_reason=f"llm:{trigger_reason}",
        )
        return record, preserved_tail, "llm"
    except Exception:
        record, preserved_tail = compact_turns(
            thread_id=thread_id,
            history_turns=history_turns,
            previous_compaction=previous_compaction,
            trigger_reason=f"deterministic_fallback:{trigger_reason}",
            preserve_tail_turns=preserve_tail_turns,
            max_summary_chars=max_summary_chars,
        )
        return record, preserved_tail, "deterministic_fallback"


def estimate_turns_tokens(turns: list[Turn]) -> int:
    return sum(estimate_tokens(t.user_message) + estimate_tokens(t.reply) for t in turns)
