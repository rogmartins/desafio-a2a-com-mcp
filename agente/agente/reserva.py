"""Fluxo de reserva: descoberta -> politica -> tools/call -> (pausa MRTR) -> retry."""

from dataclasses import dataclass, field
from typing import Any, Callable

from .mcp_client import McpClient
from .politica import ler_versao

TOOL_RESERVA = "reservar_sala"
RECUSAR = "recusar"


class AgenteError(Exception):
    """Falha do agente (nao do servidor): tool ausente, escolha invalida etc."""


@dataclass
class Pausa:
    """O que o servidor pediu em `input_required`, visto cru."""

    chave: str
    mensagem: str
    alternativas: list[str]  # na ordem do enum, sem reordenar
    request_state: str


@dataclass
class Desfecho:
    politica_versao: str
    resultado: dict[str, Any]  # o `result` do ultimo tools/call (resultType complete)
    pausa: Pausa | None = None  # preenchida se houve input_required
    escolha: str | None = None

    @property
    def is_error(self) -> bool:
        return bool(self.resultado.get("isError"))

    @property
    def reservado(self) -> bool:
        return bool((self.resultado.get("structuredContent") or {}).get("reservado"))

    def resumo(self) -> dict[str, Any]:
        if self.is_error:
            texto = " ".join(c.get("text", "") for c in self.resultado.get("content", []))
            return {"politica": self.politica_versao, "isError": True, "erro": texto}
        return {"politica": self.politica_versao, "isError": False, "resultado": self.resultado.get("structuredContent")}


def descobrir_tool(client: McpClient, nome: str) -> dict[str, Any]:
    """Descoberta em runtime: so conhece o que o `tools/list` devolver."""
    tools = {t["name"]: t for t in client.list_tools()}
    if nome not in tools:
        raise AgenteError(f"o servidor nao oferece a tool {nome!r} (oferece: {sorted(tools)})")
    return tools[nome]


def montar_argumentos(tool: dict[str, Any], valores: dict[str, str]) -> dict[str, Any]:
    """Preenche os argumentos pelo inputSchema descoberto; falta de obrigatorio e erro."""
    schema = tool.get("inputSchema") or {}
    props = schema.get("properties") or {}
    faltando = [n for n in schema.get("required", []) if valores.get(n) in (None, "")]
    if faltando:
        raise AgenteError(f"argumentos obrigatorios ausentes para {tool['name']}: {faltando}")
    return {n: valores[n] for n in props if valores.get(n) is not None}


def ler_pausa(resultado: dict[str, Any]) -> Pausa:
    pedidos = resultado.get("inputRequests") or {}
    if len(pedidos) != 1:
        raise AgenteError(f"esperava exatamente 1 inputRequest, veio {len(pedidos)}")
    (chave, pedido), = pedidos.items()
    params = pedido.get("params") or {}
    if pedido.get("method") != "elicitation/create" or params.get("mode") != "form":
        raise AgenteError(f"inputRequest nao suportado: {pedido.get('method')} / {params.get('mode')}")
    campo = ((params.get("requestedSchema") or {}).get("properties") or {}).get("sala") or {}
    alternativas = campo.get("enum") or ([campo["const"]] if "const" in campo else [])
    estado = resultado.get("requestState")
    if not alternativas or not estado:
        raise AgenteError("input_required sem alternativas ou sem requestState")
    return Pausa(chave, params.get("message", ""), list(alternativas), estado)


def executar(
    client: McpClient,
    valores: dict[str, str],
    escolha: str | None = None,
    escolher: Callable[[Pausa], str] | None = None,
) -> Desfecho:
    """Executa a reserva. `escolha` (ou `escolher`, que a pede ao usuario) resolve a pausa."""
    tool = descobrir_tool(client, TOOL_RESERVA)  # sempre antes do primeiro tools/call
    versao = ler_versao(client)
    argumentos = montar_argumentos(tool, valores)

    resultado = client.call_tool(TOOL_RESERVA, argumentos)
    if resultado.get("resultType") != "input_required":
        return Desfecho(versao, resultado)

    pausa = ler_pausa(resultado)
    if escolha is None:
        if escolher is None:
            raise AgenteError("o servidor pediu uma escolha e nenhuma foi informada")
        escolha = escolher(pausa)
    if escolha != RECUSAR and escolha not in pausa.alternativas:
        raise AgenteError(f"escolha {escolha!r} fora das alternativas oferecidas: {pausa.alternativas}")

    resposta = {"action": "decline"} if escolha == RECUSAR else {"action": "accept", "content": {"sala": escolha}}
    # Retry: mesmo tools/call, id novo (o cliente gera), mesma chave, requestState sem modificar.
    final = client.call_tool(
        TOOL_RESERVA,
        argumentos,
        inputResponses={pausa.chave: resposta},
        requestState=pausa.request_state,
    )
    if final.get("resultType") == "input_required":
        raise AgenteError("o servidor pediu input de novo depois do retry")
    return Desfecho(versao, final, pausa, escolha)
