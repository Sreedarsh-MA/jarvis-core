"""Tiny built-in MCP server used to verify the client end to end."""
from datetime import datetime

from mcp.server.mcpserver import MCPServer

server = MCPServer("jarvis-demo")


@server.tool()
def echo(text: str) -> str:
    """Echo text back unchanged."""
    return text


@server.tool()
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


@server.tool()
def get_time() -> str:
    """Return the current local date and time."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


if __name__ == "__main__":
    server.run()
