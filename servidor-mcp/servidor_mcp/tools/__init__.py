"""Tools do servidor MCP. Cada modulo expoe `register(mcp)`."""

from mcp.server.mcpserver import MCPServer

from . import salas


def register_all(mcp: MCPServer) -> None:
    salas.register(mcp)
