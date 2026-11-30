"""L4 Edge — independent entrypoints (MCP Server, HTTP API, CLI, Scheduler)."""

from edge.http_api import create_app
from edge.mcp_server import build_mcp_server

__all__ = ["build_mcp_server", "create_app"]
