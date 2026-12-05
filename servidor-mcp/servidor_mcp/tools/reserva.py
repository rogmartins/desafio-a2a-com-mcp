"""Tool `reservar_sala` (Etapa 3: so o caminho feliz; MRTR entra na Etapa 4)."""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel

from .. import politica
from ..estado import Estado, Reserva

# TODO(Etapa 4): substituir pelo fluxo MRTR (`input_required` + elicitation de
# alternativas + requestState) e por "Sem alternativas disponiveis no intervalo".
ERRO_CONFLITO_TEMPORARIO = "Conflito de horario: implementar MRTR na proxima etapa"


class ReservaOut(BaseModel):
    reserva: str | None = None
    reservado: bool = True
    sala: str | None = None
    inicio: str | None = None
    fim: str | None = None
    responsavel: str | None = None
    politica: str | None = None
    motivo: str | None = None


def register(mcp: MCPServer, estado: Estado) -> None:
    @mcp.tool(
        name="reservar_sala",
        description="Reserva uma sala. Se o intervalo estiver ocupado, pergunta qual alternativa usar.",
        structured_output=True,
    )
    def reservar_sala(sala: str, inicio: str, fim: str, responsavel: str) -> ReservaOut:
        _, ini, f = politica.validar(estado, sala, inicio, fim)
        # Conferir conflito e gravar sob o mesmo lock: duas chamadas
        # simultaneas nao reservam o mesmo intervalo nem repetem o id.
        with estado.reservas.transacao() as repo:
            if politica.conflitos(estado, sala, ini, f):
                # MRTR (Etapa 4) entra aqui: em vez de erro, calcular as salas
                # alternativas e devolver `input_required`.
                raise ToolError(ERRO_CONFLITO_TEMPORARIO)
            nova = Reserva(id=repo.proximo_id(), sala=sala, inicio=inicio, fim=fim, responsavel=responsavel)
            repo.adicionar(nova)
        return ReservaOut(
            reserva=nova.id,
            reservado=True,
            sala=nova.sala,
            inicio=nova.inicio,
            fim=nova.fim,
            responsavel=nova.responsavel,
            politica=estado.politica_versao,
        )
