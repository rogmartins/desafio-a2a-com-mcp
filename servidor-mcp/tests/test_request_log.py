import io

from starlette.testclient import TestClient

from servidor_mcp.request_log import RequestLogMiddleware
from servidor_mcp.server import build_app

from .conftest import META_OK


def test_log_registra_metodo_id_e_traceparent():
    stream = io.StringIO()
    app = RequestLogMiddleware(build_app().app, stream=stream)
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    with TestClient(app, base_url="http://127.0.0.1:7301") as c:
        c.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 7, "method": "tools/list",
                  "params": {"_meta": {**META_OK, "traceparent": tp}}},
            headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                     "MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"},
        )
    linha = stream.getvalue().strip()
    assert "method=tools/list" in linha and "id=7" in linha and f"traceparent={tp}" in linha
