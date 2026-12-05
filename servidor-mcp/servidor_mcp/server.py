"""Montagem do servidor MCP e da app ASGI (Streamable HTTP)."""

from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette

from . import SERVER_NAME, SERVER_VERSION, config
from .estado import Estado
from .request_log import RequestLogMiddleware
from .request_state import criar_seguranca
from .resources import register_all as register_resources
from .tools import register_all


def build_mcp(estado: Estado | None = None, seguranca=None) -> MCPServer:
    # Falha cedo (ConfigError) se REQUEST_STATE_SECRET nao estiver definida.
    mcp = MCPServer(
        SERVER_NAME,
        version=SERVER_VERSION,
        request_state_security=seguranca or criar_seguranca(),
    )
    estado = estado or Estado.carregar()
    register_all(mcp, estado)
    register_resources(mcp, estado)
    return mcp


def build_app() -> RequestLogMiddleware:
    """App ASGI com endpoint unico em `config.MCP_PATH`."""
    app: Starlette = build_mcp().streamable_http_app(
        streamable_http_path=config.MCP_PATH,
        json_response=True,
        host=config.HOST,
    )
    return RequestLogMiddleware(app)
