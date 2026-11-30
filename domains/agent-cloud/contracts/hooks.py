"""Lifecycle Hook & Plugin SPI contracts (L0 — zero dependencies on kernel or concrete plugins).

External domain plugins and built-in runtime extensions implement `Plugin` against `HookRegistrar`
so they depend only on `contracts` (and optionally `services`), never on `kernel` internals.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from .actor import ActorScope
from .tool import PermissionMode, ToolCallRequest, ToolExecutionResult, ToolSpec


@dataclass(slots=True)
class StepHookContext:
    actor: ActorScope
    thread_id: str
    turn_id: str
    step: int
    permission_mode: PermissionMode
    messages: list[dict[str, Any]]
    tools: list[ToolSpec]
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ToolHookContext:
    actor: ActorScope
    thread_id: str
    turn_id: str
    step: int
    permission_mode: PermissionMode
    call: ToolCallRequest
    spec: ToolSpec | None
    result: ToolExecutionResult | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class TurnStoppingContext:
    actor: ActorScope
    thread_id: str
    turn_id: str
    step: int
    reply: str
    tool_calls_count: int
    metadata: dict[str, Any] = field(default_factory=dict)


WaterfallNext = Callable[[Any], Awaitable[Any]]
WaterfallHandler = Callable[[Any, WaterfallNext], Awaitable[Any]]
TurnStoppingHandler = Callable[[TurnStoppingContext], Awaitable[str | None] | str | None]


class HookRegistrar(Protocol):
    """Registration surface exposed to plugins during `setup(host)`."""

    def on_pre_step(self, fn: WaterfallHandler) -> None: ...

    def on_before_model(self, fn: WaterfallHandler) -> None: ...

    def on_pre_tool_use(self, fn: WaterfallHandler) -> None: ...

    def on_post_tool_use(self, fn: WaterfallHandler) -> None: ...

    def on_turn_stopping(self, fn: TurnStoppingHandler) -> None: ...


class Plugin(Protocol):
    """Declarative extension interface mounted into the kernel's hook engine at runtime."""

    @property
    def name(self) -> str: ...

    def setup(self, host: HookRegistrar) -> None: ...
