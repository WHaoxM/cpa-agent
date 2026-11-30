"""Codex-style head+tail dual-budget truncation + DeepSeek-Harness-style spill-to-storage.

Upstream references:
- openai/codex: codex-rs/core/src/truncate.rs (head+tail middle elision with token & byte limits)
- deepseek-ai/deepseek-harness: packages/spill/ (evicting oversized tool results behind preview + pointer)
"""

from __future__ import annotations

from dataclasses import dataclass

from contracts import ActorScope

from .document_store import DocumentService


def estimate_tokens_fast(text: str) -> int:
    if not text:
        return 0
    return max(1, len(text.encode("utf-8")) // 3)


@dataclass(slots=True)
class SpillOutcome:
    text: str
    truncated: bool
    spilled_file_id: str | None = None
    original_chars: int = 0
    original_tokens_est: int = 0


def truncate_head_tail(
    text: str,
    *,
    max_tokens: int = 2500,
    max_bytes: int = 12_000,
    pointer_note: str = "",
) -> tuple[str, bool]:
    """Keep leading ~50% + explicit middle elision banner + trailing ~50% within both token & byte limits."""
    raw_bytes = text.encode("utf-8")
    est_tokens = estimate_tokens_fast(text)
    if len(raw_bytes) <= max_bytes and est_tokens <= max_tokens:
        return text, False

    # Effective byte cap is the stricter of max_bytes and token budget (~3 bytes/token).
    byte_cap = min(max_bytes, max(600, max_tokens * 3))
    banner_reserve = 220 + len(pointer_note.encode("utf-8"))
    content_budget = max(200, byte_cap - banner_reserve)
    half_bytes = content_budget // 2

    head = raw_bytes[:half_bytes].decode("utf-8", errors="ignore")
    tail = raw_bytes[-half_bytes:].decode("utf-8", errors="ignore")
    omitted_chars = max(0, len(text) - len(head) - len(tail))
    omitted_tokens = max(0, est_tokens - estimate_tokens_fast(head) - estimate_tokens_fast(tail))

    banner = (
        f"\n\n... [middle elided: {omitted_chars} chars / ~{omitted_tokens} tokens omitted"
        + (f"; {pointer_note}" if pointer_note else "")
        + "] ...\n\n"
    )
    return head + banner + tail, True


def spill_or_keep(
    *,
    documents: DocumentService,
    actor: ActorScope,
    tool_name: str,
    call_id: str,
    text: str,
    max_tokens: int = 2500,
    max_bytes: int = 12_000,
) -> SpillOutcome:
    """If tool output exceeds budget, persist full output to DocumentService and return head+tail + pointer."""
    raw_bytes = text.encode("utf-8")
    est_tokens = estimate_tokens_fast(text)
    if len(raw_bytes) <= max_bytes and est_tokens <= max_tokens:
        return SpillOutcome(
            text=text,
            truncated=False,
            spilled_file_id=None,
            original_chars=len(text),
            original_tokens_est=est_tokens,
        )

    doc = documents.ingest_text(
        actor,
        filename=f"spill_{tool_name}_{call_id[:8]}.txt",
        text=text,
        content_type="text/plain",
    )
    pointer = (
        f"full output saved to file_id={doc.file_id} ({doc.char_count} chars); "
        f"call read_document(file_id='{doc.file_id}', mode='read', offset=...) or mode='find' to inspect"
    )
    preview, _ = truncate_head_tail(text, max_tokens=max_tokens, max_bytes=max_bytes, pointer_note=pointer)
    return SpillOutcome(
        text=preview,
        truncated=True,
        spilled_file_id=doc.file_id,
        original_chars=len(text),
        original_tokens_est=est_tokens,
    )
