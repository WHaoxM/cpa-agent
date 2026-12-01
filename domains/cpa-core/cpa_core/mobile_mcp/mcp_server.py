"""P0 Owner-Bound Read-Only Private MCP Server for domains/cpa-core/.

Security boundary:
- Caller identity (`CPA_OWNER_KEY`) is injected strictly by the server/runtime environment.
- Tools NEVER accept arbitrary `student_id` or `owner_key` arguments from the model.

Tools exposed (P0 read-only slice):
  1. cpa_get_workbench_profile      — Read confirmed owner profile, version & D1 status
  2. cpa_interpret_school_context   — Read-only 4-layer school context (scoring_effect='none')
  3. cpa_query_personal_graph       — Read owner's private graph subgraph 4 aligned to (:Skill)
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

from cpa_core.mobile_mcp.school_context import SchoolContextInterpreter
from cpa_core.mobile_mcp.store import PrivateWorkbenchStore


def build_cpa_private_mcp_server(
    *,
    owner_key: str,
    store: PrivateWorkbenchStore,
    interpreter: SchoolContextInterpreter | None = None,
) -> _MCPServer:
    if not owner_key.strip():
        raise ValueError("CPA_OWNER_KEY must be bound by the server/runtime; refusing anonymous startup.")

    bound_owner = owner_key.strip()
    school_interp = interpreter or SchoolContextInterpreter()
    mcp = _MCPServer("cpa-core-private")

    @mcp.tool()
    def cpa_get_workbench_profile(include_resume_summary: bool = True) -> str:
        """Read the server-bound owner's confirmed career workbench profile (strictly read-only)."""
        res = store.get_workbench_profile(bound_owner, include_resume_summary=include_resume_summary)
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def cpa_interpret_school_context(
        target_direction: str = "",
        job_requirement_text: str = "",
    ) -> str:
        """Interpret the server-bound owner's school background across 4 strict layers (scoring_effect='none')."""
        wb = store.get_workbench_profile(bound_owner, include_resume_summary=False)
        profile = wb.get("profile") or {}
        res = school_interp.interpret(
            profile_version=str(profile.get("profile_version") or "none"),
            school_name=str(profile.get("school_name") or ""),
            degree=str(profile.get("degree") or ""),
            major=str(profile.get("major") or ""),
            self_described_tags=list(profile.get("self_described_tags") or []),
            target_direction=target_direction or str(profile.get("target_direction") or ""),
            job_requirement_text=job_requirement_text,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool()
    def cpa_query_personal_graph(target_role_id: str = "") -> str:
        """Query the server-bound owner's private personal knowledge graph (subgraph 4, aligned to :Skill)."""
        res = store.query_personal_graph(bound_owner, target_role_id=target_role_id)
        return json.dumps(res, ensure_ascii=False, indent=2)

    return mcp


def main() -> None:
    owner_key = os.environ.get("CPA_OWNER_KEY", "").strip()
    db_raw = os.environ.get("CPA_WORKBENCH_DB", "").strip()
    db_path = Path(db_raw).expanduser() if db_raw else (Path.home() / ".cpa-core" / "workbench.sqlite3")
    transport = "stdio"
    if len(sys.argv) > 1 and sys.argv[1] in ("stdio", "streamable-http", "sse"):
        transport = sys.argv[1]

    store = PrivateWorkbenchStore(db_path)
    server = build_cpa_private_mcp_server(owner_key=owner_key, store=store)
    server.run(transport=transport)  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
