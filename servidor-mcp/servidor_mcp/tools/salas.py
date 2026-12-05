"""Tool `listar_salas`."""

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from ..estado import Estado, SalaOut


class ListaDeSalas(BaseModel):
    salas: list[SalaOut]


def register(mcp: MCPServer, estado: Estado) -> None:
    # Retornando o modelo Pydantic, o SDK gera o outputSchema, devolve o
    # structuredContent e tambem o mesmo JSON serializado em um bloco de texto.
    @mcp.tool(
        name="listar_salas",
        description="Lista todas as salas com capacidade e recursos.",
        structured_output=True,
    )
    def listar_salas() -> ListaDeSalas:
        return ListaDeSalas(salas=estado.salas)
