"""Montagem do servidor MCP e da app ASGI (Streamable HTTP)."""

from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette

from . import SERVER_NAME, SERVER_VERSION, config
from .estado import Estado
from .request_log import RequestLogMiddleware
from .tools import register_all


def build_mcp(estado: Estado | None = None) -> MCPServer:
    mcp = MCPServer(SERVER_NAME, version=SERVER_VERSION)
    register_all(mcp, estado or Estado.carregar())
    return mcp


def build_app() -> RequestLogMiddleware:
    """App ASGI com endpoint unico em `config.MCP_PATH`."""
    app: Starlette = build_mcp().streamable_http_app(
        streamable_http_path=config.MCP_PATH,
        json_response=True,
        host=config.HOST,
    )
    return RequestLogMiddleware(app)
