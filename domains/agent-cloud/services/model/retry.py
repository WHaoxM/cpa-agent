"""Bounded exponential backoff retry wrapper for transient LLM provider failures (429/5xx/timeouts)."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

from contracts import ToolSpec

from .provider import ModelChunk, ModelProvider

_RETRYABLE_STATUS_CODES = frozenset({408, 409, 429, 500, 502, 503, 504})


def is_retryable_error(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and status in _RETRYABLE_STATUS_CODES:
        return True
    name = type(exc).__name__.lower()
    if any(tok in name for tok in ("ratelimit", "timeout", "apiconnection", "internalserver", "serviceunavailable")):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError))


@dataclass(slots=True)
class RetryPolicy:
    max_attempts: int = 3
    initial_delay_seconds: float = 0.5
    max_delay_seconds: float = 8.0
    jitter_ratio: float = 0.25


class RetryingModelProvider:
    """Wraps any ModelProvider with bounded backoff retries before first emitted token."""

    def __init__(self, inner: ModelProvider, *, policy: RetryPolicy | None = None) -> None:
        self._inner = inner
        self._policy = policy or RetryPolicy()

    @property
    def default_model(self) -> str:
        return self._inner.default_model

    @property
    def supports_image_input(self) -> bool:
        return bool(getattr(self._inner, "supports_image_input", False))

    async def stream_chat(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: Sequence[ToolSpec],
        model: str | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[ModelChunk]:
        attempt = 0
        while True:
            attempt += 1
            emitted_any = False
            try:
                async for chunk in self._inner.stream_chat(
                    messages=messages,
                    tools=tools,
                    model=model,
                    max_tokens=max_tokens,
                ):
                    emitted_any = True
                    yield chunk
                return
            except Exception as exc:
                # Never retry mid-stream after partial tokens were already forwarded to caller.
                if emitted_any or attempt >= self._policy.max_attempts or not is_retryable_error(exc):
                    raise
                base = min(
                    self._policy.max_delay_seconds,
                    self._policy.initial_delay_seconds * (2 ** (attempt - 1)),
                )
                jitter = base * self._policy.jitter_ratio * random.random()
                await asyncio.sleep(base + jitter)
