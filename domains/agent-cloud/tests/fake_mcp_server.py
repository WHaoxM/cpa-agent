"""Real runnable stdio MCP server exposing both tools and MCP resources for live end-to-end verification."""

from __future__ import annotations

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:  # pragma: no cover - mcp 1.x fallback
    from mcp.server.fastmcp import FastMCP as _MCPServer

mcp = _MCPServer("demo-calc-server")


@mcp.tool()
def add_numbers(a: int, b: int) -> str:
    """Add two integers and return the exact sum."""
    return f"sum={a + b}"


@mcp.tool()
def echo_note(note: str) -> str:
    """Echo a note verbatim."""
    return f"echo:{note}"


@mcp.resource("note://welcome")
def welcome_resource() -> str:
    """Static welcome note exposed via MCP resource protocol."""
    return "MCP_RESOURCE_OK: hello from demo-calc-server"


if __name__ == "__main__":
    mcp.run(transport="stdio")
