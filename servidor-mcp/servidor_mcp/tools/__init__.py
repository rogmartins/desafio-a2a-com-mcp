"""Tools do servidor MCP. Cada modulo expoe `register(mcp, estado)`."""

from mcp.server.mcpserver import MCPServer

from ..estado import Estado
from . import disponibilidade, reserva, salas


def register_all(mcp: MCPServer, estado: Estado) -> None:
    salas.register(mcp, estado)
    disponibilidade.register(mcp, estado)
    reserva.register(mcp, estado)
