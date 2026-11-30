"""Claude-Code-style deny-first GovernancePolicy with PreToolUse hooks and ephemeral session approvals.

Safety principles adapted from Claude Code (permissions.ts & conversationRecovery.ts):
1. Deny-first: explicit deny rules always override hooks and allow rules.
2. Session-scoped approvals live in memory ONLY and are never persisted across process restarts.
3. ActorScope is always server-bound; model-supplied identity fields are stripped.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from contracts import ActorScope, PermissionDecision, PermissionMode, ToolRiskLevel, ToolSpec

PreToolHook = Callable[[ActorScope, ToolSpec, dict[str, Any]], PermissionDecision | None]


@dataclass(slots=True)
class GateEvaluation:
    decision: PermissionDecision
    reason: str
    sanitized_args: dict[str, Any]


class GovernancePolicy:
    """Evaluates tool visibility and PreToolUse authorization before any tool executes."""

    def __init__(
        self,
        *,
        pre_tool_hooks: list[PreToolHook] | None = None,
        denied_tools: set[str] | None = None,
        auto_approved_tools: set[str] | None = None,
    ) -> None:
        self._hooks = list(pre_tool_hooks or [])
        self._denied_tools = set(denied_tools or ())
        self._auto_approved = set(auto_approved_tools or ())
        # Ephemeral in-memory approvals keyed by (owner_key, thread_id) -> set of tool_names.
        # Intentionally never written to SQLite so resumed processes start with a fresh trust domain.
        self._session_approvals: dict[tuple[str, str], set[str]] = {}

    def grant_session_approval(self, actor: ActorScope, thread_id: str, tool_name: str) -> None:
        if tool_name in self._denied_tools:
            return
        self._session_approvals.setdefault((actor.owner_key, thread_id), set()).add(tool_name)

    def has_session_approval(self, actor: ActorScope, thread_id: str, tool_name: str) -> bool:
        return tool_name in self._session_approvals.get((actor.owner_key, thread_id), ())

    def revoke_session_approvals(self, actor: ActorScope, thread_id: str) -> None:
        self._session_approvals.pop((actor.owner_key, thread_id), None)

    def is_tool_visible(self, tool: ToolSpec, mode: PermissionMode) -> bool:
        if tool.name in self._denied_tools:
            return False
        if mode == PermissionMode.READONLY and tool.risk_level != ToolRiskLevel.READ_ONLY:
            return False
        return True

    def evaluate_pre_tool_use(
        self,
        *,
        actor: ActorScope,
        mode: PermissionMode,
        tool: ToolSpec,
        arguments: dict[str, Any],
        thread_id: str = "",
        already_approved: bool = False,
    ) -> GateEvaluation:
        if arguments.get("_parse_error"):
            return GateEvaluation(
                decision=PermissionDecision.DENY,
                reason="Malformed JSON tool arguments rejected before execution.",
                sanitized_args={},
            )

        # Strip model-supplied identity override attempts; actor is always server-bound.
        sanitized = {k: v for k, v in arguments.items() if k not in {"_actor", "actor", "owner_key", "tenant_id"}}

        # Deny-first: explicit deny list ALWAYS wins over hooks, modes, or session grants.
        if tool.name in self._denied_tools:
            return GateEvaluation(
                decision=PermissionDecision.DENY,
                reason=f"Tool {tool.name!r} is explicitly denied by policy.",
                sanitized_args=sanitized,
            )

        if mode == PermissionMode.READONLY and tool.risk_level != ToolRiskLevel.READ_ONLY:
            return GateEvaluation(
                decision=PermissionDecision.DENY,
                reason=f"Tool {tool.name!r} ({tool.risk_level.value}) is forbidden in readonly mode.",
                sanitized_args=sanitized,
            )

        hook_decisions: list[PermissionDecision] = []
        for hook in self._hooks:
            override = hook(actor, tool, sanitized)
            if override == PermissionDecision.DENY:
                return GateEvaluation(
                    decision=PermissionDecision.DENY,
                    reason=f"PreToolUse hook denied {tool.name!r}.",
                    sanitized_args=sanitized,
                )
            if override is not None:
                hook_decisions.append(override)

        if PermissionDecision.ASK in hook_decisions and not already_approved:
            return GateEvaluation(
                decision=PermissionDecision.ASK,
                reason=f"PreToolUse hook requested human approval for {tool.name!r}.",
                sanitized_args=sanitized,
            )

        if tool.risk_level == ToolRiskLevel.READ_ONLY:
            return GateEvaluation(
                decision=PermissionDecision.ALLOW,
                reason="Read-only tool allowed.",
                sanitized_args=sanitized,
            )

        session_ok = bool(thread_id) and self.has_session_approval(actor, thread_id, tool.name)
        if already_approved or session_ok or mode == PermissionMode.AUTO or tool.name in self._auto_approved or PermissionDecision.ALLOW in hook_decisions:
            src = "approved" if already_approved else ("session_grant" if session_ok else mode.value)
            return GateEvaluation(
                decision=PermissionDecision.ALLOW,
                reason=f"Tool {tool.name!r} authorized ({src}).",
                sanitized_args=sanitized,
            )

        return GateEvaluation(
            decision=PermissionDecision.ASK,
            reason=f"Tool {tool.name!r} ({tool.risk_level.value}) requires user approval in default mode.",
            sanitized_args=sanitized,
        )
