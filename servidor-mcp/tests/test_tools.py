import json
from pathlib import Path

SALAS = json.loads((Path(__file__).resolve().parents[2] / "dados" / "salas.json").read_text(encoding="utf-8"))


def test_tools_list_traz_listar_salas(rpc):
    r = rpc("tools/list")
    assert r.status_code == 200
    tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    assert list(tools) == ["listar_salas"]
    tool = tools["listar_salas"]
    assert tool["inputSchema"]["type"] == "object"
    assert not tool["inputSchema"].get("properties")
    assert not tool["inputSchema"].get("required")
    assert tool["outputSchema"]["type"] == "object"
    assert "salas" in tool["outputSchema"]["properties"]


def test_tools_call_listar_salas(rpc):
    r = rpc("tools/call", {"name": "listar_salas", "arguments": {}}, name="listar_salas")
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["isError"] is False

    estruturado = result["structuredContent"]
    assert len(SALAS) == 5
    assert estruturado == {"salas": SALAS}

    blocos = [c for c in result["content"] if c["type"] == "text"]
    assert len(blocos) == 1
    assert json.loads(blocos[0]["text"]) == estruturado


def test_capabilities_tools_e_resources(rpc):
    r = rpc("server/discover")
    assert r.status_code == 200
    caps = r.json()["result"]["capabilities"]
    assert "tools" in caps
    assert "resources" in caps
