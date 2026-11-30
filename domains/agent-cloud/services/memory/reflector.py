"""Background Automatic Memory & LLM Wiki Reflector (Hermes auxiliary slot + Karpathy LLM Wiki compiler).

After each completed turn (non-subagent), enqueues a lightweight async compilation pass serialized per
`owner_key` so concurrent turns never race on `USER.md`, `MEMORY.md`, or `wiki/<domain>/<slug>.md`.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from contracts import ActorScope
from services.model import ModelProvider

from .store import FileMemoryService
from .wiki import WikiMemoryService

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


@dataclass(slots=True)
class ReflectionReport:
    turn_id: str
    thread_id: str
    owner_key: str
    status: str  # applied | skipped | failed
    user_ops: int = 0
    memory_ops: int = 0
    wiki_pages_updated: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class MemoryReflector:
    """Asynchronous background compiler extracting durable facts into USER/MEMORY and domain Wiki pages."""

    def __init__(
        self,
        *,
        model: ModelProvider,
        memory: FileMemoryService,
        wiki: WikiMemoryService,
        enabled: bool = True,
        min_turn_chars: int = 12,
    ) -> None:
        self._model = model
        self._memory = memory
        self._wiki = wiki
        self._enabled = enabled
        self._min_turn_chars = min_turn_chars
        self._owner_locks: dict[str, asyncio.Lock] = {}
        self._pending_tasks: set[asyncio.Task[Any]] = set()
        self._recent_reports: deque[ReflectionReport] = deque(maxlen=50)

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def has_pending(self) -> bool:
        return bool(self._pending_tasks)

    def recent_reports(self, actor: ActorScope, *, limit: int = 10) -> list[dict[str, Any]]:
        matched = [r for r in self._recent_reports if r.owner_key == actor.owner_key][-limit:]
        return [
            {
                "turn_id": r.turn_id,
                "thread_id": r.thread_id,
                "status": r.status,
                "user_ops": r.user_ops,
                "memory_ops": r.memory_ops,
                "wiki_pages_updated": r.wiki_pages_updated,
                "errors": r.errors,
                "created_at": r.created_at,
            }
            for r in reversed(matched)
        ]

    def enqueue_turn(
        self,
        *,
        actor: ActorScope,
        thread_id: str,
        turn_id: str,
        user_message: str,
        reply: str,
        extra_context: str = "",
    ) -> asyncio.Task[ReflectionReport] | None:
        """Schedule non-blocking background reflection after a completed turn."""
        if not self._enabled:
            return None
        if len((user_message + reply).strip()) < self._min_turn_chars:
            return None
        task = asyncio.create_task(
            self.reflect_now(
                actor=actor,
                thread_id=thread_id,
                turn_id=turn_id,
                user_message=user_message,
                reply=reply,
                extra_context=extra_context,
            ),
            name=f"memory-reflect-{turn_id}",
        )
        self._pending_tasks.add(task)
        task.add_done_callback(self._pending_tasks.discard)
        return task

    async def drain(self, *, timeout_seconds: float = 10.0) -> None:
        """Wait for any in-flight background reflection tasks before runtime shutdown."""
        if not self._pending_tasks:
            return
        tasks = list(self._pending_tasks)
        await asyncio.wait(tasks, timeout=timeout_seconds)

    async def reflect_now(
        self,
        *,
        actor: ActorScope,
        thread_id: str,
        turn_id: str,
        user_message: str,
        reply: str,
        extra_context: str = "",
    ) -> ReflectionReport:
        lock = self._owner_locks.setdefault(actor.owner_key, asyncio.Lock())
        async with lock:
            report = await self._run_single_reflection(
                actor=actor,
                thread_id=thread_id,
                turn_id=turn_id,
                user_message=user_message,
                reply=reply,
                extra_context=extra_context,
            )
            self._recent_reports.append(report)
            return report

    async def _run_single_reflection(
        self,
        *,
        actor: ActorScope,
        thread_id: str,
        turn_id: str,
        user_message: str,
        reply: str,
        extra_context: str,
    ) -> ReflectionReport:
        existing_domains = [d["domain"] for d in self._wiki.list_domains(actor)]
        wiki_index = self._wiki.build_compact_index(actor) or "(empty)"
        user_snap = self._memory.read(actor, "user")
        mem_snap = self._memory.read(actor, "memory")

        system_prompt = (
            "You are a disciplined background Memory & Personal Wiki Compiler.\n"
            "Inspect the latest conversation turn and decide whether it contains durable facts worth remembering.\n"
            "Rules:\n"
            "1. Ignore greetings, trivial small talk, or transient one-off questions (set `\"skip\": true`).\n"
            "2. Put stable personal profile/preferences into `user_updates` (keep very concise).\n"
            "3. Put active high-priority goals/facts into `memory_updates` (keep very concise).\n"
            "4. Put structured domain knowledge, plans, research notes, or document takeaways into `wiki_updates`.\n"
            f"5. Soft-guidance domain classification: prefer reusing existing domains {json.dumps(existing_domains)} "
            f"(max {self._wiki.max_domains} total domains). Only create a new lowercase slug domain if none fit.\n"
            "6. Output STRICT JSON only with schema:\n"
            '{"skip": false, "user_updates": [{"action": "add|patch|remove", "content": "...", "old_text": "..."}], '
            '"memory_updates": [{"action": "add|patch|remove", "content": "...", "old_text": "..."}], '
            '"wiki_updates": [{"domain": "slug", "slug": "topic-slug", "title": "...", "summary": "...", '
            '"content": "markdown body", "tags": ["..."], "mode": "upsert|append"}]}'
        )
        user_prompt = (
            f"## Current USER.md ({user_snap.usage_percent}%)\n{user_snap.content or '(empty)'}\n\n"
            f"## Current MEMORY.md ({mem_snap.usage_percent}%)\n{mem_snap.content or '(empty)'}\n\n"
            f"## Current Wiki Index\n{wiki_index}\n\n"
            f"## Latest Turn (thread={thread_id}, turn={turn_id})\n"
            f"User: {user_message[:3000]}\n\nAssistant: {reply[:3000]}\n"
            + (f"\n## Additional Context\n{extra_context[:2000]}\n" if extra_context else "")
        )

        raw_parts: list[str] = []
        try:
            async for chunk in self._model.stream_chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                tools=[],
                max_tokens=2048,
            ):
                if chunk.kind == "text_delta" and chunk.text:
                    raw_parts.append(chunk.text)
        except Exception as exc:
            return ReflectionReport(
                turn_id=turn_id,
                thread_id=thread_id,
                owner_key=actor.owner_key,
                status="failed",
                errors=[f"Reflection model call failed: {exc}"],
            )

        raw_text = "".join(raw_parts).strip()
        parsed = self._parse_json(raw_text)
        if parsed is None:
            return ReflectionReport(
                turn_id=turn_id,
                thread_id=thread_id,
                owner_key=actor.owner_key,
                status="failed",
                errors=["Reflection model did not return valid JSON."],
            )

        if parsed.get("skip"):
            return ReflectionReport(
                turn_id=turn_id,
                thread_id=thread_id,
                owner_key=actor.owner_key,
                status="skipped",
            )

        errors: list[str] = []
        user_ops = self._apply_memory_ops(actor, "user", parsed.get("user_updates") or [], errors)
        memory_ops = self._apply_memory_ops(actor, "memory", parsed.get("memory_updates") or [], errors)

        updated_pages: list[str] = []
        for item in parsed.get("wiki_updates") or []:
            if not isinstance(item, dict):
                continue
            domain = str(item.get("domain", "")).strip()
            slug = str(item.get("slug", "")).strip()
            content = str(item.get("content", "")).strip()
            if not domain or not slug or not content:
                continue
            try:
                page = self._wiki.write_page(
                    actor,
                    domain=domain,
                    slug=slug,
                    title=str(item.get("title", "")),
                    summary=str(item.get("summary", "")),
                    content=content,
                    tags=[str(t) for t in (item.get("tags") or []) if str(t).strip()],
                    source=f"turn:{turn_id}",
                    mode="append" if item.get("mode") == "append" else "upsert",
                )
                updated_pages.append(page.page_key)
            except Exception as exc:
                errors.append(f"wiki({domain}/{slug}): {exc}")

        status = "applied" if (user_ops or memory_ops or updated_pages) else ("failed" if errors else "skipped")
        return ReflectionReport(
            turn_id=turn_id,
            thread_id=thread_id,
            owner_key=actor.owner_key,
            status=status,
            user_ops=user_ops,
            memory_ops=memory_ops,
            wiki_pages_updated=updated_pages,
            errors=errors,
        )

    def _apply_memory_ops(
        self,
        actor: ActorScope,
        target: str,
        ops: list[Any],
        errors: list[str],
    ) -> int:
        applied = 0
        for item in ops:
            if not isinstance(item, dict):
                continue
            action = str(item.get("action", "")).strip().lower()
            content = str(item.get("content", "")).strip()
            old_text = str(item.get("old_text", "")).strip()
            try:
                if action in {"add", "patch", "replace"} and content:
                    self._memory.mutate(
                        actor,
                        target=target,
                        action=action,  # type: ignore[arg-type]
                        content=content,
                        old_text=old_text,
                    )
                    applied += 1
                elif action == "remove" and (old_text or content):
                    self._memory.mutate(
                        actor,
                        target=target,
                        action="remove",
                        old_text=old_text or content,
                    )
                    applied += 1
            except Exception as exc:
                errors.append(f"{target}.{action}: {exc}")
        return applied

    @staticmethod
    def _parse_json(raw: str) -> dict[str, Any] | None:
        if not raw:
            return None
        match = _JSON_BLOCK_RE.search(raw)
        candidate = match.group(1) if match else raw
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        try:
            obj = json.loads(candidate[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None
