import json
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from servidor_mcp.estado import Estado, Reserva
from servidor_mcp.request_log import RequestLogMiddleware
from servidor_mcp.server import build_mcp

from .conftest import META_OK

SALAS = json.loads((Path(__file__).resolve().parents[2] / "dados" / "salas.json").read_text(encoding="utf-8"))


def test_tools_list_traz_listar_salas(rpc):
    r = rpc("tools/list")
    assert r.status_code == 200
    tools = {t["name"]: t for t in r.json()["result"]["tools"]}
    assert list(tools) == ["listar_salas", "consultar_disponibilidade", "reservar_sala"]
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


# --- consultar_disponibilidade -------------------------------------------------

def h(hora, dia="2026-11-03"):
    return f"{dia}T{hora}:00-03:00"


@pytest.fixture
def consultar(rpc):
    def _consultar(sala, inicio, fim):
        r = rpc(
            "tools/call",
            {"name": "consultar_disponibilidade", "arguments": {"sala": sala, "inicio": inicio, "fim": fim}},
            name="consultar_disponibilidade",
        )
        assert r.status_code == 200
        return r.json()["result"]

    return _consultar


def texto(result):
    return " ".join(c["text"] for c in result["content"] if c["type"] == "text")


def test_consultar_disponibilidade_input_schema(rpc):
    tools = {t["name"]: t for t in rpc("tools/list").json()["result"]["tools"]}
    tool = tools["consultar_disponibilidade"]
    assert tool["inputSchema"]["type"] == "object"
    assert set(tool["inputSchema"]["properties"]) == {"sala", "inicio", "fim"}
    assert set(tool["inputSchema"]["required"]) == {"sala", "inicio", "fim"}
    assert tool["outputSchema"]["type"] == "object"


def test_erro_sala_inexistente(consultar):
    r = consultar("sala-delorean", h("09:00"), h("10:00"))
    assert r["isError"] is True
    assert "Sala inexistente: sala-delorean" in texto(r)
    assert "structuredContent" not in r or not r["structuredContent"]


def test_erro_fora_da_janela(consultar):
    msg = "Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00"
    assert msg in texto(consultar("sala-aquario", h("07:00"), h("08:00")))  # inicio antes
    assert msg in texto(consultar("sala-aquario", h("19:00"), h("21:00")))  # fim depois
    assert consultar("sala-aquario", h("07:00"), h("08:00"))["isError"] is True


def test_janela_usa_fuso_sao_paulo(consultar):
    # 11:00Z = 08:00-03:00 (dentro); 10:00Z = 07:00-03:00 (fora)
    assert consultar("sala-aquario", "2026-11-03T11:00:00Z", "2026-11-03T12:00:00Z")["isError"] is False
    assert consultar("sala-aquario", "2026-11-03T10:00:00Z", "2026-11-03T12:00:00Z")["isError"] is True


def test_erro_duracao_acima_do_limite(consultar):
    r = consultar("sala-aquario", h("09:00"), h("12:00"))
    assert r["isError"] is True
    assert "Duracao acima do limite: a politica permite no maximo 2 horas" in texto(r)


def test_duracao_de_exatamente_2h_e_valida(consultar):
    assert consultar("sala-aquario", h("09:00"), h("11:00"))["isError"] is False


@pytest.mark.parametrize("inicio,fim", [("10:00", "09:00"), ("10:00", "10:00")])
def test_erro_intervalo_invertido_ou_vazio(consultar, inicio, fim):
    r = consultar("sala-aquario", h(inicio), h(fim))
    assert r["isError"] is True
    assert "Intervalo invalido: fim deve ser posterior a inicio" in texto(r)


def test_intervalo_livre(consultar):
    r = consultar("sala-aquario", h("09:00"), h("10:00"))
    assert r["isError"] is False
    esperado = {"sala": "sala-aquario", "livre": True, "conflitos": []}
    assert r["structuredContent"] == esperado
    assert json.loads(texto(r)) == esperado


def test_intervalo_conflitante_com_reservas_json(consultar):
    r = consultar("sala-garagem", h("14:30"), h("15:30"))
    assert r["isError"] is False
    esperado = {
        "sala": "sala-garagem",
        "livre": False,
        "conflitos": [
            {"id": "res-0001", "inicio": h("14:00"), "fim": h("15:00"), "responsavel": "Marty"}
        ],
    }
    assert r["structuredContent"] == esperado
    assert json.loads(texto(r)) == esperado


def test_reserva_de_outra_sala_nao_conflita(consultar):
    # res-0001 e da sala-garagem; sala-fusca no mesmo horario esta livre.
    assert consultar("sala-fusca", h("14:00"), h("15:00"))["structuredContent"]["livre"] is True


def test_intervalos_encostados_nao_conflitam(consultar):
    assert consultar("sala-garagem", h("15:00"), h("16:00"))["structuredContent"]["livre"] is True
    assert consultar("sala-garagem", h("13:00"), h("14:00"))["structuredContent"]["livre"] is True


def test_consulta_considera_reservas_em_memoria():
    """O repositorio e compartilhado: reserva adicionada em runtime passa a conflitar."""
    estado = Estado.carregar()
    estado.reservas.adicionar(
        Reserva(id="res-9999", sala="sala-aquario", inicio=h("09:00"), fim=h("10:00"), responsavel="Doc")
    )
    app = RequestLogMiddleware(build_mcp(estado).streamable_http_app(host="127.0.0.1"))
    with TestClient(app, base_url="http://127.0.0.1:7301") as c:
        r = c.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "consultar_disponibilidade",
                "arguments": {"sala": "sala-aquario", "inicio": h("09:30"), "fim": h("10:30")},
                "_meta": META_OK}},
            headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2026-07-28",
                     "Mcp-Method": "tools/call", "Mcp-Name": "consultar_disponibilidade"},
        )
    sc = r.json()["result"]["structuredContent"]
    assert sc["livre"] is False and sc["conflitos"][0]["id"] == "res-9999"


# --- ordem de prioridade dos erros ----------------------------------------------

def test_prioridade_sala_inexistente_sobre_intervalo_invertido(consultar):
    r = consultar("sala-delorean", h("10:00"), h("09:00"))
    assert "Sala inexistente: sala-delorean" in texto(r)
    assert "Intervalo invalido" not in texto(r)


def test_prioridade_janela_sobre_duracao(consultar):
    # 07:00-12:00 viola janela e duracao: vale o primeiro (janela).
    assert "Fora da janela de uso" in texto(consultar("sala-aquario", h("07:00"), h("12:00")))


def test_prioridade_janela_sobre_intervalo_invertido(consultar):
    assert "Fora da janela de uso" in texto(consultar("sala-aquario", h("21:00"), h("09:00")))
