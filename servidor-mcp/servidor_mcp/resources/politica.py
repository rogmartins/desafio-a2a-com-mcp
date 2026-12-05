"""Resource `politica://uso`: politica de uso das salas (dados/politica-de-uso.md)."""

from mcp.server.mcpserver import MCPServer

from ..estado import Estado

URI = "politica://uso"


def register(mcp: MCPServer, estado: Estado) -> None:
    # URI desconhecida em resources/read: o SDK responde -32602 (nunca `contents` vazio).
    @mcp.resource(
        URI,
        name="politica-de-uso",
        title="Politica de uso das salas",
        description="Regras de uso das salas de reuniao (janela, duracao maxima e sobreposicao).",
        mime_type="text/markdown",
    )
    def politica_de_uso() -> str:
        return estado.politica_texto
