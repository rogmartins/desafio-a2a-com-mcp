"""Tool `reservar_sala`, com o ciclo MRTR (input_required + elicitation) no conflito.

Fluxo:
1. Pedido sem conflito -> cria a reserva (`resultType: complete`).
2. Conflito -> calcula alternativas. Nenhuma: erro de execucao. Alguma: confere
   a capability de elicitation (form) e devolve `input_required` com uma
   elicitation e um `requestState` que carrega o pedido original inteiro.
3. Retry (mesmo tools/call, id novo, `inputResponses` + `requestState`) ->
   o estado ja chega verificado pelo SDK (HMAC, expiracao, vinculo com os
   argumentos); o pedido e reconstruido a partir do que foi selado.

O servidor nao guarda nada entre o passo 2 e o 3.
"""

import json

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp_types import (
    INVALID_PARAMS,
    MISSING_REQUIRED_CLIENT_CAPABILITY,
    ClientCapabilities,
    ElicitationCapability,
    ElicitRequest,
    ElicitRequestFormParams,
    FormElicitationCapability,
    InputRequiredResult,
    MissingRequiredClientCapabilityErrorData,
)
from pydantic import BaseModel

from .. import politica
from ..estado import Estado, Reserva

ERRO_SEM_ALTERNATIVA = "Sem alternativas disponiveis no intervalo"
ERRO_ESCOLHA_INVALIDA = "Escolha invalida: a sala escolhida nao esta entre as alternativas oferecidas"
ERRO_SALA_OCUPADA = "Conflito de horario: a sala escolhida foi ocupada antes da confirmacao"
MOTIVO_RECUSA = "Reserva recusada pelo usuario"
MENSAGEM_ELICITATION = "A sala pedida esta ocupada nesse intervalo. Escolha uma alternativa."

# Chave do mapa `inputRequests`, atribuida pelo servidor e devolvida pelo cliente.
CHAVE_ESCOLHA = "escolha_de_sala"


class ReservaOut(BaseModel):
    reserva: str | None = None
    reservado: bool = True
    sala: str | None = None
    inicio: str | None = None
    fim: str | None = None
    responsavel: str | None = None
    politica: str | None = None
    motivo: str | None = None


class _PedidoSelado(BaseModel):
    """Conteudo do requestState: tudo que e preciso para refazer o pedido."""

    sala: str
    inicio: str
    fim: str
    responsavel: str
    alternativas: list[str]


def _exigir_elicitation_form(ctx: Context) -> None:
    caps = ctx.client_capabilities
    if caps is not None and caps.elicitation is not None and caps.elicitation.form is not None:
        return
    faltando = ClientCapabilities(elicitation=ElicitationCapability(form=FormElicitationCapability()))
    raise MCPError(
        code=MISSING_REQUIRED_CLIENT_CAPABILITY,
        message="Client did not declare the form elicitation capability required by reservar_sala",
        data=MissingRequiredClientCapabilityErrorData(required_capabilities=faltando).model_dump(
            by_alias=True, mode="json", exclude_none=True
        ),
    )


def _pedir_escolha(alternativas: list[str], pedido: _PedidoSelado) -> InputRequiredResult:
    # Uma unica alternativa vira `enum` de um elemento (JSON Schema valido e aceito).
    schema = {
        "type": "object",
        "properties": {
            "sala": {
                "type": "string",
                "title": "Sala",
                "description": "Sala alternativa escolhida",
                "enum": alternativas,
            }
        },
        "required": ["sala"],
    }
    return InputRequiredResult(
        input_requests={
            CHAVE_ESCOLHA: ElicitRequest(
                params=ElicitRequestFormParams(message=MENSAGEM_ELICITATION, requested_schema=schema)
            )
        },
        # O SDK sela (HMAC + expiracao) este texto antes de ir para o fio.
        request_state=pedido.model_dump_json(),
    )


def register(mcp: MCPServer, estado: Estado) -> None:
    def criar(sala: str, inicio: str, fim: str, responsavel: str, ini, f) -> ReservaOut | None:
        """Cria a reserva se o intervalo continua livre; None se alguem ocupou."""
        with estado.reservas.transacao() as repo:
            if politica.conflitos(estado, sala, ini, f):
                return None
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

    def concluir_retry(ctx: Context, sala: str, inicio: str, fim: str, responsavel: str) -> ReservaOut:
        try:
            selado = _PedidoSelado.model_validate_json(ctx.request_state or "")
        except ValueError:
            raise MCPError(code=INVALID_PARAMS, message="Invalid or expired requestState") from None
        # Argumentos divergentes: o SDK ja rejeita (o envelope sela um digest dos
        # argumentos originais). Esta checagem e redundante de proposito: o pedido
        # e SEMPRE reconstruido do estado selado, nunca dos argumentos do cliente.
        if (sala, inicio, fim, responsavel) != (selado.sala, selado.inicio, selado.fim, selado.responsavel):
            raise MCPError(code=INVALID_PARAMS, message="Invalid or expired requestState")

        resposta = (ctx.input_responses or {}).get(CHAVE_ESCOLHA)
        if resposta is None:
            raise MCPError(code=INVALID_PARAMS, message=f"inputResponses sem a chave {CHAVE_ESCOLHA!r}")
        if resposta.action != "accept":  # decline ou cancel
            return ReservaOut(reservado=False, motivo=MOTIVO_RECUSA)

        escolha = (resposta.content or {}).get("sala")
        if not isinstance(escolha, str) or escolha not in selado.alternativas:
            raise ToolError(ERRO_ESCOLHA_INVALIDA)
        _, ini, f = politica.validar(estado, escolha, selado.inicio, selado.fim)
        reserva = criar(escolha, selado.inicio, selado.fim, selado.responsavel, ini, f)
        if reserva is None:
            raise ToolError(ERRO_SALA_OCUPADA)
        return reserva

    @mcp.tool(
        name="reservar_sala",
        description="Reserva uma sala. Se o intervalo estiver ocupado, pergunta qual alternativa usar.",
        structured_output=True,
    )
    def reservar_sala(
        sala: str, inicio: str, fim: str, responsavel: str, ctx: Context
    ) -> ReservaOut | InputRequiredResult:
        if ctx.request_state is not None:
            return concluir_retry(ctx, sala, inicio, fim, responsavel)

        sala_obj, ini, f = politica.validar(estado, sala, inicio, fim)
        if (reserva := criar(sala, inicio, fim, responsavel, ini, f)) is not None:
            return reserva

        # Conflito: MRTR.
        alternativas = politica.alternativas(estado, sala_obj, ini, f)
        if not alternativas:
            raise ToolError(ERRO_SEM_ALTERNATIVA)
        _exigir_elicitation_form(ctx)
        return _pedir_escolha(
            alternativas,
            _PedidoSelado(sala=sala, inicio=inicio, fim=fim, responsavel=responsavel, alternativas=alternativas),
        )
