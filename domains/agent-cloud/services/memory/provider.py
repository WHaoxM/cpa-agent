"""External MemoryProvider extension seam adapted from Hermes Agent `agent/memory_provider.py`.

Built-in curated memory (USER.md / MEMORY.md) always remains separate from external providers
(e.g. vector memory, Mem0, knowledge graph, or OpenViking). At most one external provider may
be attached per runtime, injecting recalled snippets into the current user context rather than
mutating the frozen system prompt prefix.
"""

from __future__ import annotations

from typing import Any, Protocol

from contracts import ActorScope


class ExternalMemoryProvider(Protocol):
    """Pluggable external memory backend (vector DB / knowledge graph / Mem0)."""

    @property
    def name(self) -> str: ...

    async def prefetch(self, actor: ActorScope, query: str, *, limit: int = 5) -> str:
        """Recall relevant external memories for the current user message (injected in <memory-context>)."""
        ...

    async def sync_turn(
        self,
        actor: ActorScope,
        *,
        thread_id: str,
        turn_id: str,
        user_message: str,
        assistant_reply: str,
    ) -> None:
        """Persist or index a completed turn into the external memory backend."""
        ...

    async def search(self, actor: ActorScope, query: str, *, limit: int = 5) -> list[dict[str, Any]]:
        """Optional structured recall backing `session_search` when configured."""
        ...
