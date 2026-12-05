"""Resources do servidor MCP. Cada modulo expoe `register(mcp, estado)`."""

from mcp.server.mcpserver import MCPServer

from ..estado import Estado
from . import politica


def register_all(mcp: MCPServer, estado: Estado) -> None:
    politica.register(mcp, estado)
