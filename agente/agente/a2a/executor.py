"""Executa o pedido de reserva no servidor MCP (reaproveita o cliente da Etapa 5)."""

import json
from dataclasses import dataclass

from .. import config
from ..mcp_client import McpClient, McpError
from ..reserva import AgenteError, tentar
from .pedido import Pedido

# Placeholder da Etapa 6: a pausa de verdade (INPUT_REQUIRED) e a ponte da Etapa 7.
MSG_PAUSA_NAO_IMPLEMENTADA = "Pausa/MRTR ainda nao implementada nesta etapa"


@dataclass
class Desfecho:
    sucesso: bool
    texto: str  # mensagem de status da Task
    artifact: str | None = None  # JSON da reserva (so no sucesso)


def executar_pedido(pedido: Pedido, traceparent: str | None = None) -> Desfecho:
    try:
        with McpClient(url=config.MCP_URL, traceparent=traceparent) as client:
            t = tentar(client, pedido.como_valores())
    except McpError as exc:
        return Desfecho(False, f"Falha ao falar com o servidor MCP: {exc}")
    except AgenteError as exc:
        return Desfecho(False, str(exc))

    if t.pausa is not None:
        return Desfecho(False, MSG_PAUSA_NAO_IMPLEMENTADA)
    res = t.resultado
    if res.get("isError"):
        # Mensagem da tool, como veio, sem reescrever.
        return Desfecho(False, " ".join(c.get("text", "") for c in res.get("content", [])))
    sc = res.get("structuredContent") or {}
    reserva = {
        "reserva": sc.get("reserva"),
        "sala": sc.get("sala"),
        "inicio": sc.get("inicio"),
        "fim": sc.get("fim"),
        "responsavel": sc.get("responsavel"),
        "politica": sc.get("politica") or t.politica_versao,
    }
    return Desfecho(True, f"Reserva {reserva['reserva']} confirmada na {reserva['sala']}.", json.dumps(reserva))
