"""Tiny MCP server for tests (stdio)."""

import os

from mcp.server.mcpserver import MCPServer

app = MCPServer("demo")


@app.tool()
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


@app.tool()
def secret_env(name: str) -> str:
    """Return an environment variable of the server process (to test env handling)."""
    return os.environ.get(name, "<unset>")


@app.tool()
def fail(message: str) -> str:
    """Always fails."""
    raise ValueError(message)


if __name__ == "__main__":
    app.run()
