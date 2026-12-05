from pathlib import Path

from .conftest import KEY_CAPS, KEY_VERSION, META_OK, PROTOCOLO

POLITICA = (Path(__file__).resolve().parents[2] / "dados" / "politica-de-uso.md").read_bytes().decode("utf-8")


def test_read_politica_uso(rpc):
    r = rpc("resources/read", {"uri": "politica://uso"}, name="politica://uso")
    assert r.status_code == 200
    result = r.json()["result"]
    assert result["resultType"] == "complete"
    (conteudo,) = result["contents"]
    assert conteudo["uri"] == "politica://uso"
    assert conteudo["mimeType"] == "text/markdown"
    assert conteudo["text"] == POLITICA
    assert conteudo["text"].startswith("versao: 2026-11-01")


def test_read_uri_inexistente_devolve_32602(rpc):
    r = rpc("resources/read", {"uri": "politica://inexistente"}, name="politica://inexistente")
    assert r.status_code == 400
    corpo = r.json()
    assert corpo["error"]["code"] == -32602
    assert "result" not in corpo


def test_read_sem_meta_e_rejeitado(rpc):
    r = rpc("resources/read", {"uri": "politica://uso"}, meta=None, name="politica://uso")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == -32602


def test_read_com_meta_incompleto_e_rejeitado(rpc):
    for meta in ({KEY_VERSION: PROTOCOLO}, {KEY_CAPS: {}}):
        r = rpc("resources/read", {"uri": "politica://uso"}, meta=meta, name="politica://uso")
        assert r.status_code == 400
        assert r.json()["error"]["code"] == -32602


def test_resources_list_traz_a_politica(rpc):
    r = rpc("resources/list")
    assert r.status_code == 200
    (recurso,) = r.json()["result"]["resources"]
    assert recurso["uri"] == "politica://uso"
    assert recurso["mimeType"] == "text/markdown"


def test_capability_resources_declarada(rpc):
    caps = rpc("server/discover").json()["result"]["capabilities"]
    assert "resources" in caps and "tools" in caps


def test_read_e_registrado_no_stderr(capfd, client):
    client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 77, "method": "resources/read",
              "params": {"uri": "politica://uso", "_meta": {**META_OK, "traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"}}},
        headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOLO,
                 "Mcp-Method": "resources/read", "Mcp-Name": "politica://uso"},
    )
    err = capfd.readouterr().err
    assert "method=resources/read id=77 traceparent=00-" + "a" * 32 in err
