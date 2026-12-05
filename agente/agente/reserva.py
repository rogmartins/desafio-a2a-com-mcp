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


@dataclass
class Tentativa:
    """Primeira rodada: descoberta + politica + tools/call, com a pausa (se houver) vista crua."""

    politica_versao: str
    argumentos: dict[str, Any]
    resultado: dict[str, Any]  # `result` do tools/call (complete ou input_required)
    pausa: Pausa | None = None


def tentar(client: McpClient, valores: dict[str, str]) -> Tentativa:
    """Descoberta -> leitura da politica -> primeiro `tools/call`. Nao resolve a pausa."""
    tool = descobrir_tool(client, TOOL_RESERVA)  # sempre antes do primeiro tools/call
    versao = ler_versao(client)
    argumentos = montar_argumentos(tool, valores)
    resultado = client.call_tool(TOOL_RESERVA, argumentos)
    pausa = ler_pausa(resultado) if resultado.get("resultType") == "input_required" else None
    return Tentativa(versao, argumentos, resultado, pausa)


def retomar(client: McpClient, t: Tentativa, escolha: str) -> dict[str, Any]:
    """Retry da pausa: mesmo tools/call, id novo, mesma chave, requestState sem modificar."""
    assert t.pausa is not None
    if escolha != RECUSAR and escolha not in t.pausa.alternativas:
        raise AgenteError(f"escolha {escolha!r} fora das alternativas oferecidas: {t.pausa.alternativas}")
    resposta = {"action": "decline"} if escolha == RECUSAR else {"action": "accept", "content": {"sala": escolha}}
    final = client.call_tool(
        TOOL_RESERVA,
        t.argumentos,
        inputResponses={t.pausa.chave: resposta},
        requestState=t.pausa.request_state,
    )
    if final.get("resultType") == "input_required":
        raise AgenteError("o servidor pediu input de novo depois do retry")
    return final


def executar(
    client: McpClient,
    valores: dict[str, str],
    escolha: str | None = None,
    escolher: Callable[[Pausa], str] | None = None,
) -> Desfecho:
    """Executa a reserva. `escolha` (ou `escolher`, que a pede ao usuario) resolve a pausa."""
    t = tentar(client, valores)
    if t.pausa is None:
        return Desfecho(t.politica_versao, t.resultado)
    if escolha is None:
        if escolher is None:
            raise AgenteError("o servidor pediu uma escolha e nenhuma foi informada")
        escolha = escolher(t.pausa)
    final = retomar(client, t, escolha)
    return Desfecho(t.politica_versao, final, t.pausa, escolha)
