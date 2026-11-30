"""Declarative AgentProfile configuration and minimal built-in standalone profiles (zero business-domain coupling).

Vertical business apps (e.g., personal-career-agent, university-advisor) live OUTSIDE `domains/agent-cloud/`
and inject their own `AgentProfile` instances + MCP servers + `Plugin` extensions into `AgentCloudRuntime`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from contracts import PermissionMode
from kernel import ImplicitContextProvider
from services.tools import MCPServerConfig

_DEFAULT_SKILL_DIR = Path(__file__).resolve().parent / "sample_skills"


@dataclass(slots=True)
class AgentProfile:
    """Declarative Agent runtime profile: prompt, default permission mode, skills, MCP servers, and context hook."""

    app_id: str
    system_prompt: str
    default_permission_mode: PermissionMode = PermissionMode.DEFAULT
    skill_dirs: list[Path] = field(default_factory=list)
    skill_allowlist: set[str] | None = None
    mcp_servers: list[MCPServerConfig] = field(default_factory=list)
    implicit_context_provider: ImplicitContextProvider | None = None


def default_personal_assistant_profile() -> AgentProfile:
    return AgentProfile(
        app_id="personal_assistant",
        system_prompt=(
            "You are a disciplined, transparent Personal Agent built on agent-cloud.\n"
            "Think clearly, act only through authorized tools, distinguish verified facts from assumptions, "
            "and keep answers concise and actionable."
        ),
        default_permission_mode=PermissionMode.DEFAULT,
        skill_dirs=[_DEFAULT_SKILL_DIR],
    )


def default_subagent_profile() -> AgentProfile:
    return AgentProfile(
        app_id="subagent",
        system_prompt=(
            "You are an isolated read-only subagent executing a focused TaskPacket.\n"
            "Use only the provided context and read-only tools. Return a crisp, factual result directly answering the goal."
        ),
        default_permission_mode=PermissionMode.READONLY,
        skill_dirs=[],
    )
