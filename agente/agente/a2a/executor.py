"""Executa reservas no servidor MCP (reaproveita o cliente da Etapa 5) e traduz o resultado.

A ponte: o `input_required` do MCP vira uma pausa da Task (`PausaMcp`), guardada fora da
Task; a continuacao A2A vira o retry do `tools/call` original.
"""

import json
from dataclasses import dataclass
from typing import Any

from .. import config
from ..mcp_client import McpClient, McpError
from ..reserva import AgenteError, Pausa, Tentativa, retomar, tentar
from .pedido import RECUSAR, Pedido


@dataclass(frozen=True)
class PausaMcp:
    """O que o agente precisa guardar de uma pausa para repetir o request original.

    `request_state` e OPACO: guardado e ecoado, nunca aberto, nunca devolvido ao cliente A2A.
    """

    argumentos: dict[str, Any]
    chave: str
    request_state: str
    alternativas: list[str]  # na ordem do enum

    def __repr__(self) -> str:  # o requestState nao deve vazar nem em log/traceback
        return f"PausaMcp(chave={self.chave!r}, alternativas={self.alternativas!r}, request_state=<opaco>)"


@dataclass
class Desfecho:
    sucesso: bool
    texto: str  # mensagem de status da Task
    artifact: str | None = None  # JSON da reserva (so no sucesso)
    pausa: PausaMcp | None = None  # conflito: a Task deve pausar
    cancelado: bool = False  # recusa: conclusao normal, Task CANCELED


def linha_alternativas(alternativas: list[str]) -> str:
    """A unica mensagem de uma pausa, byte a byte: `alternativas: a, b` (sem prefixo nem pontuacao)."""
    return "alternativas: " + ", ".join(alternativas)


def _texto_erro(res: dict[str, Any]) -> str:
    return " ".join(c.get("text", "") for c in res.get("content", []))  # mensagem da tool, como veio


def _concluir(res: dict[str, Any], politica: str) -> Desfecho:
    if res.get("isError"):
        return Desfecho(False, _texto_erro(res))
    sc = res.get("structuredContent") or {}
    reserva = {
        "reserva": sc.get("reserva"),
        "sala": sc.get("sala"),
        "inicio": sc.get("inicio"),
        "fim": sc.get("fim"),
        "responsavel": sc.get("responsavel"),
        "politica": sc.get("politica") or politica,
    }
    return Desfecho(True, f"Reserva {reserva['reserva']} confirmada na {reserva['sala']}.", json.dumps(reserva))


def _cliente(traceparent: str | None) -> McpClient:
    # Mesmo trace-id em todos os requests MCP da Task; span-id novo a cada request.
    return McpClient(url=config.MCP_URL, traceparent=traceparent, renovar_span=True)


def executar_pedido(pedido: Pedido, traceparent: str | None = None) -> Desfecho:
    """Primeira rodada: descoberta, politica e `reservar_sala`."""
    try:
        with _cliente(traceparent) as client:
            t: Tentativa = tentar(client, pedido.como_valores())
    except McpError as exc:
        return Desfecho(False, f"Falha ao falar com o servidor MCP: {exc}")
    except AgenteError as exc:
        return Desfecho(False, str(exc))

    if t.pausa is not None:
        pausa = PausaMcp(t.argumentos, t.pausa.chave, t.pausa.request_state, t.pausa.alternativas)
        return Desfecho(False, linha_alternativas(pausa.alternativas), pausa=pausa)
    return _concluir(t.resultado, t.politica_versao)


def continuar_pedido(pausa: PausaMcp, escolha: str, traceparent: str | None = None) -> Desfecho:
    """Retry da pausa: `escolha` JA validada contra `pausa.alternativas` (ou `recusar`).

    Novo id de JSON-RPC (contador do processo), mesma chave, `requestState` intacto.
    """
    t = Tentativa("", pausa.argumentos, {}, Pausa(pausa.chave, "", pausa.alternativas, pausa.request_state))
    try:
        with _cliente(traceparent) as client:
            res = retomar(client, t, escolha)
    except McpError as exc:
        return Desfecho(False, f"Falha ao concluir a reserva no servidor MCP: {exc}")
    except AgenteError as exc:
        return Desfecho(False, str(exc))

    if escolha == RECUSAR and not res.get("isError"):
        return Desfecho(False, "Reserva recusada pelo usuario.", cancelado=True)
    return _concluir(res, "")
