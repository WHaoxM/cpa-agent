"""KV-cache friendly ContextBuilder implementing Hermes Frozen-Snapshot memory + slot-budgeted dynamic context."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

from contracts import (
    ActorScope,
    AssembledContext,
    CompactionRecord,
    ContextSlotBudget,
    ExplicitContext,
    ImplicitContextRef,
    Turn,
    TurnStatus,
)
from services.files import DocumentService, ImageAttachmentStore, describe_image_with_vision_model
from services.memory import ExternalMemoryProvider, FileMemoryService, WikiMemoryService
from services.model import ModelProvider
from services.skills import SkillRegistry

ImplicitContextProvider = Callable[[ActorScope, ImplicitContextRef], Awaitable[str] | str]


def estimate_tokens(text: str) -> int:
    """Conservative UTF-8 byte-based token estimate (safe for both CJK and Latin text)."""
    if not text:
        return 0
    return max(1, len(text.encode("utf-8")) // 3)


class ContextBuilder:
    """Assembles model-ready messages separating frozen KV-cache prefix from dynamic per-turn state."""

    def __init__(
        self,
        *,
        memory: FileMemoryService,
        documents: DocumentService,
        skills: SkillRegistry,
        implicit_provider: ImplicitContextProvider | None = None,
        external_memory: ExternalMemoryProvider | None = None,
        wiki: WikiMemoryService | None = None,
        attachments: ImageAttachmentStore | None = None,
        vision_model: ModelProvider | None = None,
        supports_image_input: bool = False,
    ) -> None:
        self._memory = memory
        self._documents = documents
        self._skills = skills
        self._implicit_provider = implicit_provider
        self._external_memory = external_memory
        self._wiki = wiki
        self._attachments = attachments
        self._vision_model = vision_model
        self._supports_image_input = supports_image_input

    def build_frozen_memory_block(self, actor: ActorScope) -> str:
        """Combine L1 hot memory (USER.md + MEMORY.md) with compact L2 Wiki INDEX.md for KV-cache prefix."""
        parts = [self._memory.build_frozen_snapshot(actor).strip()]
        if self._wiki is not None:
            wiki_idx = self._wiki.build_compact_index(actor).strip()
            if wiki_idx:
                parts.append(wiki_idx)
        return "\n\n".join(p for p in parts if p)

    def build_static_prefix(self, base_system_prompt: str, *, frozen_memory_snapshot: str = "") -> str:
        """Purely static session prefix (base rules + skills + Hermes/Wiki frozen memory snapshot) for KV cache hits."""
        parts = [
            base_system_prompt.strip(),
            (
                "## Core Operating Rules\n"
                "- Never claim a document was read in full when coverage is partial or catalog_only.\n"
                "- Never fabricate tool outputs, file contents, or external facts.\n"
                "- Check injected persistent memory and the Wiki Knowledge Index before calling `session_search`; "
                "use `wiki_read` / `wiki_search` to pull domain details on demand.\n"
                "- Respect tool permissions; if a tool is denied or awaiting approval, explain clearly."
            ),
        ]
        if frozen_memory_snapshot.strip():
            parts.append(f"## Persistent Memory (Frozen Session Snapshot)\n{frozen_memory_snapshot.strip()}")

        catalog = self._skills.list_catalog()
        if catalog:
            lines = ["## Available Skills (load on demand via `load_skill`)"]
            for item in catalog:
                lines.append(f"- `{item['name']}`: {item['description']}")
            parts.append("\n".join(lines))
        return "\n\n".join(parts)

    async def build(
        self,
        *,
        actor: ActorScope,
        base_system_prompt: str,
        history_turns: list[Turn],
        latest_compaction: CompactionRecord | None,
        explicit_context: ExplicitContext,
        implicit_context: ImplicitContextRef,
        budget: ContextSlotBudget,
        include_memory: bool = True,
        frozen_memory_snapshot: str | None = None,
    ) -> AssembledContext:
        mem_snapshot = ""
        if include_memory:
            mem_snapshot = (
                frozen_memory_snapshot
                if frozen_memory_snapshot is not None
                else self.build_frozen_memory_block(actor)
            )
        static_prefix = self.build_static_prefix(base_system_prompt, frozen_memory_snapshot=mem_snapshot)
        dynamic_sections: list[str] = []
        truncated_slots: list[str] = []
        document_notices: list[dict[str, Any]] = []

        if latest_compaction is not None:
            dynamic_sections.append(
                f"## Prior Thread Summary (compacted {latest_compaction.compacted_message_count} turns)\n"
                f"{latest_compaction.summary.strip()}"
            )

        if self._implicit_provider is not None and (
            implicit_context.surface != "standalone" or implicit_context.active_refs or implicit_context.metadata
        ):
            raw_implicit = self._implicit_provider(actor, implicit_context)
            implicit_text = await raw_implicit if hasattr(raw_implicit, "__await__") else raw_implicit
            implicit_text = str(implicit_text or "").strip()
            if implicit_text:
                if len(implicit_text) > budget.implicit_context_max_chars:
                    marker = "\n...[implicit context truncated]"
                    implicit_text = (
                        implicit_text[: max(0, budget.implicit_context_max_chars - len(marker))] + marker
                    )
                    truncated_slots.append("implicit_context")
                dynamic_sections.append(
                    f"## Active Surface Context ({implicit_context.surface})\n{implicit_text}"
                )

        if explicit_context.selected_refs:
            dynamic_sections.append(
                "## User Selected References\n"
                + json.dumps(explicit_context.selected_refs, ensure_ascii=False)
            )

        # Hermes pattern: external memory provider recall is injected in user turn (<memory-context>),
        # NEVER into the static system prompt prefix!
        ext_memory_block = ""
        if include_memory and self._external_memory is not None:
            try:
                recalled = (await self._external_memory.prefetch(actor, explicit_context.message)).strip()
                if recalled:
                    if len(recalled) > budget.memory_max_chars:
                        recalled = recalled[: budget.memory_max_chars] + "\n...[external memory truncated]"
                        truncated_slots.append("external_memory")
                    ext_memory_block = f"<memory-context provider=\"{self._external_memory.name}\">\n{recalled}\n</memory-context>"
            except Exception:
                ext_memory_block = ""

        # Materialize attached documents with explicit complete/partial semantics.
        doc_blocks: list[str] = []
        remaining_doc_budget = budget.document_inline_max_chars
        for fid in explicit_context.file_ids:
            mat = self._documents.materialize_for_context(
                actor,
                fid,
                inline_budget_chars=max(200, remaining_doc_budget),
            )
            if not mat.get("ok"):
                notice = {"file_id": fid, "complete": False, "error": mat.get("error")}
                document_notices.append(notice)
                doc_blocks.append(f"[Attached file `{fid}` unavailable: {mat.get('error')}]")
                truncated_slots.append(f"document:{fid}")
                continue
            if mat.get("complete"):
                content = str(mat["content"])
                remaining_doc_budget = max(0, remaining_doc_budget - len(content))
                document_notices.append(
                    {"file_id": fid, "filename": mat["filename"], "complete": True, "total_chars": mat["total_chars"]}
                )
                doc_blocks.append(
                    f"### Attached Document `{mat['filename']}` (file_id={fid}, complete=true, chars={mat['total_chars']})\n"
                    f"{content}"
                )
            else:
                document_notices.append(
                    {
                        "file_id": fid,
                        "filename": mat["filename"],
                        "complete": False,
                        "coverage": mat["coverage"],
                        "total_chars": mat["total_chars"],
                    }
                )
                truncated_slots.append(f"document:{fid}")
                doc_blocks.append(
                    f"### Attached Document `{mat['filename']}` (file_id={fid}, complete=false, coverage=catalog_only, total_chars={mat['total_chars']})\n"
                    f"Sections: {json.dumps(mat.get('sections', []), ensure_ascii=False)}\n"
                    f"Note: {mat.get('instruction')}"
                )

        # Materialize attached images following DSH/Codex route-capability projection.
        image_url_parts: list[dict[str, Any]] = []
        for img_id in explicit_context.image_ids:
            if self._attachments is None:
                document_notices.append({"attachment_id": img_id, "kind": "image", "complete": False, "error": "Image store unavailable"})
                doc_blocks.append(f"[Attached image `{img_id}` unavailable: image attachment store not configured.]")
                truncated_slots.append(f"image:{img_id}")
                continue
            ref = self._attachments.get_ref(actor, img_id)
            if ref is None:
                document_notices.append({"attachment_id": img_id, "kind": "image", "complete": False, "error": "Image not found or access denied"})
                doc_blocks.append(f"[Attached image `{img_id}` unavailable: not found or access denied.]")
                truncated_slots.append(f"image:{img_id}")
                continue
            if self._supports_image_input:
                loaded_img = self._attachments.to_data_url(actor, img_id)
                if loaded_img is not None:
                    _, data_url = loaded_img
                    image_url_parts.append({"type": "image_url", "image_url": {"url": data_url}})
                    document_notices.append(
                        {
                            "attachment_id": ref.attachment_id,
                            "kind": "image",
                            "filename": ref.filename,
                            "media_type": ref.media_type,
                            "width": ref.width,
                            "height": ref.height,
                            "complete": True,
                            "mode": "native_image_url",
                        }
                    )
                    doc_blocks.append(
                        f"### Attached Image `{ref.filename}` (attachment_id={ref.attachment_id}, {ref.width}x{ref.height} {ref.media_type}, passed natively)"
                    )
                    continue
            if self._vision_model is not None:
                vis = await describe_image_with_vision_model(
                    actor=actor,
                    attachment_id=img_id,
                    attachments=self._attachments,
                    documents=self._documents,
                    vision_model=self._vision_model,
                )
                if vis.get("ok"):
                    document_notices.append(
                        {
                            "attachment_id": ref.attachment_id,
                            "kind": "image",
                            "filename": ref.filename,
                            "file_id": vis.get("file_id"),
                            "complete": True,
                            "mode": "auxiliary_vision_summary",
                        }
                    )
                    doc_blocks.append(
                        f"### Attached Image `{ref.filename}` (attachment_id={ref.attachment_id}, analyzed via auxiliary vision model -> file_id={vis.get('file_id')})\n"
                        f"{vis.get('summary', '')}"
                    )
                    continue
            # Explicit capability refusal on text-only route (never silently drop image).
            document_notices.append(
                {
                    "attachment_id": ref.attachment_id,
                    "kind": "image",
                    "filename": ref.filename,
                    "complete": False,
                    "mode": "unsupported_text_only",
                    "error": "Active model is text-only and no AGENT_VISION_MODEL auxiliary slot is configured.",
                }
            )
            truncated_slots.append(f"image:{ref.attachment_id}")
            doc_blocks.append(
                f"### Attached Image `{ref.filename}` (attachment_id={ref.attachment_id}, complete=false)\n"
                "Note: Active model is text-only and no auxiliary vision model (`AGENT_VISION_MODEL`) is configured. "
                "Do NOT guess image contents; inform the user clearly."
            )

        dynamic_tail = "\n\n".join(dynamic_sections)

        messages: list[dict[str, Any]] = [{"role": "system", "content": static_prefix}]
        if dynamic_tail:
            messages.append({"role": "system", "content": dynamic_tail})

        eligible = [t for t in history_turns if t.status in {TurnStatus.COMPLETED, TurnStatus.PARTIAL}]
        max_pairs = max(1, budget.history_max_messages // 2)
        if len(eligible) > max_pairs:
            eligible = eligible[-max_pairs:]
            truncated_slots.append("history")

        for turn in eligible:
            messages.append({"role": "user", "content": turn.user_message})
            if turn.reply:
                messages.append({"role": "assistant", "content": turn.reply})

        user_parts: list[str] = []
        if ext_memory_block:
            user_parts.append(ext_memory_block)
        if doc_blocks:
            user_parts.append("\n\n".join(doc_blocks))
        user_parts.append(explicit_context.message)
        user_text = "\n\n---\n".join(user_parts) if len(user_parts) > 1 else explicit_context.message
        if image_url_parts:
            user_content: Any = [{"type": "text", "text": user_text}, *image_url_parts]
        else:
            user_content = user_text
        messages.append({"role": "user", "content": user_content})

        est = 0
        for m in messages:
            c = m.get("content", "")
            if isinstance(c, list):
                for part in c:
                    if isinstance(part, dict) and part.get("type") == "text":
                        est += estimate_tokens(str(part.get("text", "")))
                    elif isinstance(part, dict) and part.get("type") == "image_url":
                        est += 600  # conservative fixed token budget per image block
            else:
                est += estimate_tokens(str(c))
        return AssembledContext(
            system_static_prefix=static_prefix,
            system_dynamic_tail=dynamic_tail,
            messages=messages,
            estimated_tokens=est,
            truncated_slots=truncated_slots,
            complete=len(truncated_slots) == 0,
            document_notices=document_notices,
        )
