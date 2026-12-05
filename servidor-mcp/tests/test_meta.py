import pytest

from .conftest import KEY_CAPS, KEY_VERSION, PROTOCOLO


@pytest.mark.parametrize(
    "meta",
    [
        pytest.param(None, id="sem-meta"),
        pytest.param({}, id="meta-vazio"),
        pytest.param({KEY_VERSION: PROTOCOLO}, id="sem-clientCapabilities"),
        pytest.param({KEY_CAPS: {}}, id="sem-protocolVersion"),
        pytest.param({"traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"}, id="so-traceparent"),
    ],
)
def test_meta_ausente_ou_incompleto_e_rejeitado(rpc, meta):
    r = rpc("tools/list", meta=meta, id=42)
    assert r.status_code == 400
    corpo = r.json()
    assert corpo["id"] == 42
    assert corpo["error"]["code"] == -32602


def test_nao_infere_meta_de_request_anterior(rpc):
    assert rpc("tools/list").status_code == 200
    # O request seguinte, sem _meta, nao herda nada do anterior.
    r = rpc("tools/list", meta=None)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == -32602
