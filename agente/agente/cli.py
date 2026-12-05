"""CLI: `python -m agente reservar --sala ... --inicio ... --fim ... --responsavel ... [--escolha ...]`.

stdout: uma unica linha JSON com o desfecho (parseavel).
stderr: acompanhamento humano (politica, pausa, alternativas).
Subcomandos: `reservar` (cliente MCP) e `servir` (servidor A2A).
Codigos de saida: 0 reservado ou recusado; 1 erro de execucao da tool; 2 erro de protocolo/conexao; 3 uso/agente.
"""

import argparse
import json
import sys

from . import config
from .mcp_client import McpClient, McpError
from .reserva import RECUSAR, AgenteError, Pausa, executar


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _perguntar(pausa: Pausa) -> str:
    _log(f"{pausa.mensagem}\nAlternativas: {', '.join(pausa.alternativas)} (ou '{RECUSAR}')")
    # Prompt no stderr: o stdout fica reservado para o JSON do desfecho.
    print("escolha> ", end="", file=sys.stderr, flush=True)
    linha = sys.stdin.readline()
    if not linha:
        raise AgenteError("sem --escolha e sem entrada interativa")
    return linha.strip()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agente", description="Agente da Central de Salas (cliente MCP)")
    p.add_argument("--url", default=config.MCP_URL, help="endpoint MCP (padrao: AGENTE_MCP_URL ou %(default)s)")
    p.add_argument("--traceparent", default=None, help="traceparent W3C a propagar no _meta (opcional)")
    sub = p.add_subparsers(dest="comando", required=True)
    r = sub.add_parser("reservar", help="reserva uma sala")
    r.add_argument("--sala", required=True)
    r.add_argument("--inicio", required=True, help="ISO 8601, ex.: 2026-11-03T14:00:00-03:00")
    r.add_argument("--fim", required=True)
    r.add_argument("--responsavel", required=True)
    r.add_argument("--escolha", default=None, help=f"id da sala alternativa ou '{RECUSAR}' (se omitido, pergunta)")
    sub.add_parser("servir", help=f"sobe o servidor A2A (padrao: {config.A2A_HOST}:{config.A2A_PORT})")
    return p


def servir() -> int:
    import uvicorn

    from .a2a.server import build_app

    _log(f"agente A2A em http://{config.A2A_HOST}:{config.A2A_PORT}  (card: /.well-known/agent-card.json, rpc: {config.A2A_PATH}; MCP: {config.MCP_URL})")
    uvicorn.run(build_app(), host=config.A2A_HOST, port=config.A2A_PORT, log_level="info")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.comando == "servir":
        return servir()
    try:
        with McpClient(url=args.url, traceparent=args.traceparent) as client:
            desfecho = executar(
                client,
                {"sala": args.sala, "inicio": args.inicio, "fim": args.fim, "responsavel": args.responsavel},
                escolha=args.escolha,
                escolher=_perguntar,
            )
    except McpError as exc:
        _log(f"erro de protocolo: {exc}")
        return 2
    except AgenteError as exc:
        _log(f"erro: {exc}")
        return 3

    _log(f"politica de uso: versao {desfecho.politica_versao}")
    if desfecho.pausa:
        _log(f"pausa: {desfecho.pausa.mensagem}")
        _log(f"alternativas: {', '.join(desfecho.pausa.alternativas)}")
        _log(f"escolha: {desfecho.escolha}")
    print(json.dumps(desfecho.resumo(), ensure_ascii=False), flush=True)
    return 1 if desfecho.is_error else 0
