"""Declarative AgentProfile configuration and minimal built-in standalone profiles (zero business-domain coupling).

Vertical business apps (e.g., personal-career-agent, university-advisor) live OUTSIDE `domains/agent-cloud/`
and inject their own `AgentProfile` instances + MCP servers + `Plugin` extensions into `AgentCloudRuntime`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from typing import Any

import yaml

from contracts import PermissionMode
from kernel import ImplicitContextProvider
from services.tools import MCPServerConfig

_DEFAULT_SKILL_DIR = Path(__file__).resolve().parent / "sample_skills"
_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env(value: str) -> str:
    return _ENV_RE.sub(lambda m: os.environ.get(m.group(1), ""), value)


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


def load_profile_from_yaml(path: str | Path, *, base_dir: str | Path | None = None) -> AgentProfile:
    """Load an external declarative AgentProfile YAML (e.g. deploy/profiles/*.yaml) with ${ENV} expansion."""
    profile_path = Path(path).expanduser().resolve()
    root = Path(base_dir).expanduser().resolve() if base_dir is not None else profile_path.parent.parent.parent
    raw: dict[str, Any] = yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}
    prof = raw.get("profile") or raw

    def _resolve_path(p_str: str) -> Path:
        expanded = Path(_expand_env(p_str)).expanduser()
        return expanded if expanded.is_absolute() else (root / expanded)

    skill_dirs = [_resolve_path(str(d)) for d in (prof.get("skill_dirs") or [])]
    raw_allow = prof.get("skill_allowlist")
    allowlist = {str(s).strip() for s in raw_allow if str(s).strip()} if raw_allow is not None else None

    mcp_servers: list[MCPServerConfig] = []
    for srv in raw.get("mcp_servers") or []:
        if not srv.get("enabled", True):
            continue
        cmd_raw = _expand_env(str(srv.get("command") or ""))
        cmd_path = Path(cmd_raw)
        if cmd_raw and not cmd_path.is_absolute() and ("/" in cmd_raw or "\\" in cmd_raw):
            cmd_raw = os.path.abspath(str(root / cmd_raw))
        env_map: dict[str, str] = {}
        for k, v in (srv.get("env") or {}).items():
            val = _expand_env(str(v))
            if k == "PYTHONPATH" and val and not Path(val).is_absolute():
                val = os.path.abspath(str(root / val))
            env_map[str(k)] = val
        mcp_servers.append(
            MCPServerConfig(
                name=str(srv["name"]),
                transport=str(srv.get("transport") or "stdio"),  # type: ignore[arg-type]
                command=cmd_raw,
                args=[_expand_env(str(a)) for a in (srv.get("args") or [])],
                env=env_map or None,
                url=_expand_env(str(srv.get("url") or "")),
                tool_loading=str(srv.get("tool_loading") or "eager"),  # type: ignore[arg-type]
            )
        )

    perm_raw = str(prof.get("default_permission_mode") or "default").strip().lower()
    perm = PermissionMode(perm_raw) if perm_raw in {"readonly", "default", "auto"} else PermissionMode.DEFAULT
    default_prompt = default_personal_assistant_profile().system_prompt
    return AgentProfile(
        app_id=str(prof.get("app_id") or "personal_assistant"),
        system_prompt=str(prof.get("system_prompt") or default_prompt),
        default_permission_mode=perm,
        skill_dirs=skill_dirs,
        skill_allowlist=allowlist,
        mcp_servers=mcp_servers,
    )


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
