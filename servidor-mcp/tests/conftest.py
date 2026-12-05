import os

# Antes de qualquer build_app(): o servidor se recusa a subir sem a chave.
os.environ.setdefault("REQUEST_STATE_SECRET", "segredo-de-teste-" + "x" * 32)

import pytest
from starlette.testclient import TestClient

from servidor_mcp.server import build_app

PROTOCOLO = "2026-07-28"
KEY_VERSION = "io.modelcontextprotocol/protocolVersion"
KEY_CAPS = "io.modelcontextprotocol/clientCapabilities"
META_OK = {KEY_VERSION: PROTOCOLO, KEY_CAPS: {"elicitation": {"form": {}}}}


@pytest.fixture(scope="module")
def client():
    # Host 127.0.0.1:7301: o SDK valida o header Host (protecao DNS rebinding).
    with TestClient(build_app(), base_url="http://127.0.0.1:7301") as c:
        yield c


@pytest.fixture
def rpc(client):
    def _rpc(method, params=None, *, meta="ok", id=1, name=None):
        params = dict(params or {})
        if meta == "ok":
            params["_meta"] = dict(META_OK)
        elif meta is not None:
            params["_meta"] = meta
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOLO,
            "Mcp-Method": method,
        }
        if name:
            headers["Mcp-Name"] = name
        return client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": id, "method": method, "params": params},
            headers=headers,
        )

    return _rpc
