"""Cliente MCP proprio sobre HTTP (revisao 2026-07-28, stateless).

Cada request leva os headers obrigatorios e o `_meta` com protocolVersion e
clientCapabilities. Nao usa o SDK `mcp`: o `input_required` chega cru ao codigo
do agente, que decide o que fazer — nenhum callback de elicitation responde
sozinho.
"""

import itertools
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

import httpx

from . import config

CLIENT_CAPABILITIES = {"elicitation": {"form": {}}}
KEY_VERSION = "io.modelcontextprotocol/protocolVersion"
KEY_CAPS = "io.modelcontextprotocol/clientCapabilities"


# Contador de ids de JSON-RPC unico no processo: um retry nunca repete o id de um request
# anterior, nem de outro cliente/Task.
_IDS = itertools.count(1)

_TRACEPARENT = re.compile(r"^00-(?P<trace>[0-9a-f]{32})-(?P<span>[0-9a-f]{16})-(?P<flags>[0-9a-f]{2})$")


def trace_id(traceparent: str | None) -> str | None:
    """trace-id de um traceparent W3C valido (None se ausente ou malformado)."""
    m = _TRACEPARENT.match(traceparent or "")
    return m.group("trace") if m and m.group("trace") != "0" * 32 else None


class McpError(Exception):
    """Erro de protocolo (JSON-RPC `error`) ou resposta que nao e JSON-RPC valido."""

    def __init__(self, code: int | None, message: str, data: Any = None, http_status: int | None = None):
        super().__init__(f"[{code}] {message}" if code is not None else message)
        self.code, self.message, self.data, self.http_status = code, message, data, http_status


@dataclass
class RequestEnviado:
    """Registro do que foi enviado, para inspecao (testes e depuracao)."""

    id: int
    method: str
    headers: dict[str, str]
    body: dict[str, Any]


@dataclass
class McpClient:
    url: str = config.MCP_URL
    traceparent: str | None = None
    # True: cada request leva o MESMO trace-id e um span-id novo (um span por chamada).
    renovar_span: bool = False
    timeout: float = 30.0
    historico: list[RequestEnviado] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._http = httpx.Client(timeout=self.timeout)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "McpClient":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # --- nucleo -----------------------------------------------------------------

    def _meta(self) -> dict[str, Any]:
        meta: dict[str, Any] = {KEY_VERSION: config.PROTOCOL_VERSION, KEY_CAPS: CLIENT_CAPABILITIES}
        if self.traceparent:
            m = _TRACEPARENT.match(self.traceparent)
            if self.renovar_span:
                # Modo ponte A2A: so propaga o que for um traceparent W3C valido.
                if m and trace_id(self.traceparent):
                    meta["traceparent"] = f"00-{m.group('trace')}-{secrets.token_hex(8)}-{m.group('flags')}"
            else:
                meta["traceparent"] = self.traceparent
        return meta

    def request(self, method: str, params: dict[str, Any] | None = None, name: str | None = None) -> dict[str, Any]:
        """Envia um request e devolve o `result`. Levanta McpError no `error` do JSON-RPC."""
        req_id = next(_IDS)
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": config.PROTOCOL_VERSION,
            "Mcp-Method": method,
        }
        if name is not None:  # tools/call -> nome da tool; resources/read -> URI
            headers["Mcp-Name"] = name
        body = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": {**(params or {}), "_meta": self._meta()}}
        self.historico.append(RequestEnviado(req_id, method, headers, body))

        try:
            resp = self._http.post(self.url, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise McpError(None, f"falha ao falar com {self.url}: {exc}") from exc
        try:
            payload = resp.json()
        except ValueError:
            raise McpError(None, f"resposta nao-JSON (HTTP {resp.status_code})", http_status=resp.status_code) from None
        if "error" in payload:
            e = payload["error"]
            raise McpError(e.get("code"), e.get("message", ""), e.get("data"), resp.status_code)
        if "result" not in payload:
            raise McpError(None, "resposta sem result nem error", http_status=resp.status_code)
        return payload["result"]

    # --- operacoes MCP ----------------------------------------------------------

    def list_tools(self) -> list[dict[str, Any]]:
        return self.request("tools/list")["tools"]

    def read_resource(self, uri: str) -> list[dict[str, Any]]:
        return self.request("resources/read", {"uri": uri}, name=uri)["contents"]

    def call_tool(self, name: str, arguments: dict[str, Any], **extra: Any) -> dict[str, Any]:
        """`extra` carrega `inputResponses` e `requestState` no retry."""
        return self.request("tools/call", {"name": name, "arguments": arguments, **extra}, name=name)
