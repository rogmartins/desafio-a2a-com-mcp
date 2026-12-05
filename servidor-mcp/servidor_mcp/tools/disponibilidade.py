"""Tool `consultar_disponibilidade`."""

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from .. import politica
from ..estado import Estado


class ConflitoOut(BaseModel):
    id: str
    inicio: str
    fim: str
    responsavel: str


class Disponibilidade(BaseModel):
    sala: str
    livre: bool
    conflitos: list[ConflitoOut]


def register(mcp: MCPServer, estado: Estado) -> None:
    @mcp.tool(
        name="consultar_disponibilidade",
        description="Diz se uma sala esta livre no intervalo, e quais reservas conflitam.",
        structured_output=True,
    )
    def consultar_disponibilidade(sala: str, inicio: str, fim: str) -> Disponibilidade:
        _, ini, f = politica.validar(estado, sala, inicio, fim)
        achados = politica.conflitos(estado, sala, ini, f)
        return Disponibilidade(
            sala=sala,
            livre=not achados,
            conflitos=[ConflitoOut(id=r.id, inicio=r.inicio, fim=r.fim, responsavel=r.responsavel) for r in achados],
        )
