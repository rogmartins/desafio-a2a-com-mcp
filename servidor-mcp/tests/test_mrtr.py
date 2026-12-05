"""MRTR de reservar_sala: input_required, elicitation, requestState e retry."""

import json
import os
import subprocess
import sys
import time as _time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from servidor_mcp.estado import Estado, Reserva, ReservaRepo, SalaOut
from servidor_mcp.request_log import RequestLogMiddleware
from servidor_mcp.request_state import (
    ConfigError,
    HmacRequestStateCodec,
    carregar_segredo,
    carregar_ttl,
    criar_seguranca,
)
from servidor_mcp.server import build_app, build_mcp

from .conftest import KEY_CAPS, KEY_VERSION, PROTOCOLO

CAPS_FORM = {"elicitation": {"form": {}}}
SERVIDOR_DIR = Path(__file__).resolve().parents[1]


def h(hora, dia="2026-11-03"):
    return f"{dia}T{hora}:00-03:00"


class Cliente:
    """Cliente MCP minimo sobre TestClient; cada chamada leva um id de JSON-RPC novo."""

    def __init__(self, app):
        self._tc = TestClient(app, base_url="http://127.0.0.1:7301")
        self._tc.__enter__()
        self._id = 0

    def fechar(self):
        self._tc.__exit__(None, None, None)

    def post(self, tool, args, caps=CAPS_FORM, **extra):
        self._id += 1
        params = {"name": tool, "arguments": args,
                  "_meta": {KEY_VERSION: PROTOCOLO, KEY_CAPS: caps}, **extra}
        return self._tc.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": self._id, "method": "tools/call", "params": params},
            headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOLO,
                     "Mcp-Method": "tools/call", "Mcp-Name": tool},
        )

    def reservar(self, sala, inicio, fim, responsavel="Marty", caps=CAPS_FORM, **extra):
        args = {"sala": sala, "inicio": inicio, "fim": fim, "responsavel": responsavel}
        return self.post("reservar_sala", args, caps, **extra)

    def consultar(self, sala, inicio, fim):
        return self.post("consultar_disponibilidade", {"sala": sala, "inicio": inicio, "fim": fim}).json()["result"]


@pytest.fixture
def cliente():
    c = Cliente(build_app())
    yield c
    c.fechar()


def pedir_conflito(c, sala="sala-garagem", ini=h("14:00"), fim=h("15:00"), resp="Marty"):
    """Provoca o conflito e devolve (chave, enum, requestState)."""
    r = c.reservar(sala, ini, fim, resp)
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["resultType"] == "input_required"
    (chave, pedido), = res["inputRequests"].items()
    enum = pedido["params"]["requestedSchema"]["properties"]["sala"]["enum"]
    return chave, enum, res["requestState"]


def retry(c, chave, estado, resposta, sala="sala-garagem", ini=h("14:00"), fim=h("15:00"), resp="Marty"):
    return c.reservar(sala, ini, fim, resp, inputResponses={chave: resposta}, requestState=estado)


ACEITA_FUSCA = {"action": "accept", "content": {"sala": "sala-fusca"}}


# --- conflito -> input_required -----------------------------------------------------

def test_conflito_com_alternativas_devolve_input_required(cliente):
    r = cliente.reservar("sala-garagem", h("14:00"), h("15:00"))
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["resultType"] == "input_required"
    assert len(res["inputRequests"]) == 1
    (chave, pedido), = res["inputRequests"].items()
    assert chave
    assert pedido["method"] == "elicitation/create"
    assert pedido["params"]["mode"] == "form"
    assert pedido["params"]["message"]
    schema = pedido["params"]["requestedSchema"]
    assert schema["type"] == "object"
    assert schema["properties"]["sala"]["type"] == "string"
    assert schema["properties"]["sala"]["enum"] == ["sala-fusca", "sala-mirante"]
    assert schema["required"] == ["sala"]
    assert isinstance(res["requestState"], str) and res["requestState"]


def test_alternativa_unica(cliente):
    # sala-fusca (12) pedida; candidatas: garagem (12) e mirante (20). Ocupa a garagem
    # no mesmo horario para sobrar so a mirante.
    cliente.reservar("sala-garagem", h("11:00"), h("12:00"))
    cliente.reservar("sala-fusca", h("11:00"), h("12:00"))
    r = cliente.reservar("sala-fusca", h("11:00"), h("12:00"))
    enum = list(r.json()["result"]["inputRequests"].values())[0]["params"]["requestedSchema"]["properties"]["sala"]["enum"]
    assert enum == ["sala-mirante"]


def test_alternativas_ordem_e_limite_de_tres():
    salas = [
        SalaOut(id="pedida", nome="P", capacidade=4, recursos=[]),
        SalaOut(id="z-sala", nome="Z", capacidade=4, recursos=[]),
        SalaOut(id="a-sala", nome="A", capacidade=4, recursos=[]),
        SalaOut(id="pequena", nome="x", capacidade=2, recursos=[]),  # menor: nunca
        SalaOut(id="ocupada", nome="O", capacidade=5, recursos=[]),  # conflito: nunca
        SalaOut(id="m-sala", nome="M", capacidade=6, recursos=[]),
        SalaOut(id="n-sala", nome="N", capacidade=8, recursos=[]),
        SalaOut(id="o-sala", nome="O2", capacidade=20, recursos=[]),
    ]
    reservas = [
        Reserva(id="res-0001", sala="pedida", inicio=h("09:00"), fim=h("10:00"), responsavel="X"),
        Reserva(id="res-0002", sala="ocupada", inicio=h("09:30"), fim=h("10:30"), responsavel="Y"),
    ]
    estado = Estado(salas=salas, reservas=ReservaRepo(reservas), politica_versao="2026-11-01")
    c = Cliente(RequestLogMiddleware(build_mcp(estado).streamable_http_app(host="127.0.0.1")))
    try:
        _, enum, _ = pedir_conflito(c, "pedida", h("09:00"), h("10:00"))
    finally:
        c.fechar()
    # capacidade crescente, empate por id; "pequena" e "ocupada" fora; max 3
    assert enum == ["a-sala", "z-sala", "m-sala"]


def test_conflito_sem_alternativa_devolve_erro_de_execucao(cliente):
    assert cliente.reservar("sala-mirante", h("11:00"), h("12:00")).json()["result"]["isError"] is False
    r = cliente.reservar("sala-mirante", h("11:00"), h("12:00"), "Biff")
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["isError"] is True
    assert "Sem alternativas disponiveis no intervalo" in res["content"][0]["text"]
    assert "inputRequests" not in res and "requestState" not in res


def test_sem_alternativa_nao_exige_capability(cliente):
    cliente.reservar("sala-mirante", h("11:00"), h("12:00"))
    r = cliente.reservar("sala-mirante", h("11:00"), h("12:00"), caps={})
    assert r.status_code == 200 and "Sem alternativas disponiveis no intervalo" in r.text


# --- capability ---------------------------------------------------------------------

@pytest.mark.parametrize("caps", [{}, {"elicitation": {}}, {"sampling": {}}, {"elicitation": {"url": {}}}])
def test_sem_capability_de_elicitation_form_devolve_32021(cliente, caps):
    r = cliente.reservar("sala-garagem", h("14:00"), h("15:00"), caps=caps)
    assert r.status_code == 400
    erro = r.json()["error"]
    assert erro["code"] == -32021
    assert erro["data"]["requiredCapabilities"] == {"elicitation": {"form": {}}}


def test_reserva_livre_nao_exige_capability(cliente):
    r = cliente.reservar("sala-aquario", h("09:00"), h("10:00"), caps={})
    assert r.status_code == 200 and r.json()["result"]["isError"] is False


# --- retry ----------------------------------------------------------------------------

def test_retry_accept_conclui_na_sala_escolhida(cliente):
    chave, enum, estado = pedir_conflito(cliente)
    r = retry(cliente, chave, estado, ACEITA_FUSCA)
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["resultType"] == "complete" and res["isError"] is False
    assert res["structuredContent"] == {
        "reserva": "res-0003", "reservado": True, "sala": "sala-fusca",
        "inicio": h("14:00"), "fim": h("15:00"), "responsavel": "Marty",
        "politica": "2026-11-01", "motivo": None,
    }
    assert json.loads(res["content"][0]["text"]) == res["structuredContent"]
    # a reserva existe de verdade
    assert cliente.consultar("sala-fusca", h("14:00"), h("15:00"))["structuredContent"]["livre"] is False


def test_retry_com_escolha_fora_do_enum_nao_reserva(cliente):
    chave, _, estado = pedir_conflito(cliente)
    r = retry(cliente, chave, estado, {"action": "accept", "content": {"sala": "sala-porao"}})
    assert r.json()["result"]["isError"] is True
    assert cliente.consultar("sala-porao", h("14:00"), h("15:00"))["structuredContent"]["livre"] is True


@pytest.mark.parametrize("acao", ["decline", "cancel"])
def test_retry_decline_ou_cancel_conclui_sem_reservar(cliente, acao):
    chave, _, estado = pedir_conflito(cliente)
    r = retry(cliente, chave, estado, {"action": acao})
    assert r.status_code == 200
    res = r.json()["result"]
    assert res["resultType"] == "complete"
    assert not res.get("isError")
    sc = res["structuredContent"]
    assert sc["reservado"] is False and sc["motivo"] and sc["reserva"] is None
    for sala in ("sala-fusca", "sala-mirante"):
        assert cliente.consultar(sala, h("14:00"), h("15:00"))["structuredContent"]["livre"] is True
    # nenhum id consumido
    assert cliente.reservar("sala-aquario", h("09:00"), h("10:00")).json()["result"]["structuredContent"]["reserva"] == "res-0003"


def test_retry_sem_input_responses_e_rejeitado(cliente):
    _, _, estado = pedir_conflito(cliente)
    r = cliente.reservar("sala-garagem", h("14:00"), h("15:00"), requestState=estado)
    assert r.status_code == 400 and r.json()["error"]["code"] == -32602


def test_retry_com_chave_errada_e_rejeitado(cliente):
    _, _, estado = pedir_conflito(cliente)
    r = retry(cliente, "outra-chave", estado, ACEITA_FUSCA)
    assert r.status_code == 400 and r.json()["error"]["code"] == -32602


# --- integridade, expiracao e argumentos divergentes -------------------------------

def test_request_state_adulterado_e_rejeitado(cliente):
    chave, _, estado = pedir_conflito(cliente)
    for pos in (5, len(estado) // 2, len(estado) - 1):  # prefixo, payload, mac
        ruim = estado[:pos] + ("A" if estado[pos] != "A" else "B") + estado[pos + 1:]
        r = retry(cliente, chave, ruim, ACEITA_FUSCA)
        assert r.status_code == 400, pos
        assert r.json()["error"]["code"] == -32602, pos
    assert cliente.consultar("sala-fusca", h("14:00"), h("15:00"))["structuredContent"]["livre"] is True


def test_request_state_de_outra_chave_e_rejeitado(cliente, monkeypatch):
    chave, _, estado = pedir_conflito(cliente)
    monkeypatch.setenv("REQUEST_STATE_SECRET", "outra-chave-" + "y" * 40)
    outro = Cliente(build_app())
    try:
        r = retry(outro, chave, estado, ACEITA_FUSCA)
    finally:
        outro.fechar()
    assert r.status_code == 400 and r.json()["error"]["code"] == -32602


def test_request_state_expirado_e_rejeitado(cliente, monkeypatch):
    chave, _, estado = pedir_conflito(cliente)
    ttl = carregar_ttl()

    class RelogioAdiantado:
        @staticmethod
        def time():
            return _time.time() + ttl + 1

    monkeypatch.setattr("mcp.server.request_state.time", RelogioAdiantado)
    r = retry(cliente, chave, estado, ACEITA_FUSCA)
    assert r.status_code == 400 and r.json()["error"]["code"] == -32602
    monkeypatch.undo()
    assert cliente.consultar("sala-fusca", h("14:00"), h("15:00"))["structuredContent"]["livre"] is True


def test_request_state_ainda_valido_antes_de_expirar(cliente, monkeypatch):
    chave, _, estado = pedir_conflito(cliente)
    ttl = carregar_ttl()

    class RelogioQuaseExpirado:
        @staticmethod
        def time():
            return _time.time() + ttl - 30

    monkeypatch.setattr("mcp.server.request_state.time", RelogioQuaseExpirado)
    assert retry(cliente, chave, estado, ACEITA_FUSCA).json()["result"]["isError"] is False


@pytest.mark.parametrize(
    "divergente",
    [
        dict(sala="sala-mirante"),
        dict(ini=h("13:00"), fim=h("14:00")),
        dict(resp="Biff"),
    ],
)
def test_argumentos_divergentes_no_retry_nao_viram_reserva(cliente, divergente):
    chave, _, estado = pedir_conflito(cliente, resp="Doc")
    kw = {"sala": "sala-garagem", "ini": h("14:00"), "fim": h("15:00"), "resp": "Doc", **divergente}
    r = retry(cliente, chave, estado, ACEITA_FUSCA, **kw)
    # Abordagem escolhida: rejeitar o estado (-32602). Nada e reservado.
    assert r.status_code == 400 and r.json()["error"]["code"] == -32602
    for sala in ("sala-fusca", "sala-mirante", "sala-garagem"):
        for ini, fim in ((h("14:00"), h("15:00")), (h("13:00"), h("14:00"))):
            conflitos = cliente.consultar(sala, ini, fim)["structuredContent"]["conflitos"]
            assert all(c["responsavel"] != "Biff" for c in conflitos)
    assert cliente.consultar("sala-fusca", h("14:00"), h("15:00"))["structuredContent"]["livre"] is True


def test_estado_sobrevive_a_restart():
    """O servidor nao guarda nada: outro processo com a mesma chave conclui o retry."""
    a = Cliente(build_app())
    try:
        chave, _, estado = pedir_conflito(a)
    finally:
        a.fechar()
    b = Cliente(build_app())  # app nova, Estado novo
    try:
        r = retry(b, chave, estado, ACEITA_FUSCA)
    finally:
        b.fechar()
    sc = r.json()["result"]["structuredContent"]
    assert sc["reservado"] is True and sc["sala"] == "sala-fusca"


def test_retry_detecta_sala_ocupada_entre_as_rodadas(cliente):
    chave, _, estado = pedir_conflito(cliente)
    assert cliente.reservar("sala-fusca", h("14:00"), h("15:00"), "Biff").json()["result"]["isError"] is False
    r = retry(cliente, chave, estado, ACEITA_FUSCA)
    res = r.json()["result"]
    assert res["isError"] is True and "Conflito de horario" in res["content"][0]["text"]
    conflitos = cliente.consultar("sala-fusca", h("14:00"), h("15:00"))["structuredContent"]["conflitos"]
    assert [c["responsavel"] for c in conflitos] == ["Biff"]


# --- codec e configuracao ---------------------------------------------------------------

def test_codec_ida_e_volta_e_rejeita_qualquer_alteracao():
    from mcp.server.request_state import InvalidRequestState

    codec = HmacRequestStateCodec(b"k" * 32)
    token = codec.seal(b'{"a":1}')
    assert codec.unseal(token) == b'{"a":1}'
    for i in range(len(token)):
        ruim = token[:i] + ("A" if token[i] != "A" else "B") + token[i + 1:]
        with pytest.raises(InvalidRequestState):
            codec.unseal(ruim)
    for ruim in ("", "v1h.", "v1h..", "lixo", token + "x", token.replace("v1h.", "v2h.", 1)):
        with pytest.raises(InvalidRequestState):
            codec.unseal(ruim)
    with pytest.raises(InvalidRequestState):
        HmacRequestStateCodec(b"z" * 32).unseal(token)


def test_segredo_ausente_falha_de_forma_clara():
    with pytest.raises(ConfigError, match="REQUEST_STATE_SECRET nao definida") as exc:
        carregar_segredo({})
    assert "secrets.token_hex(32)" in str(exc.value)
    with pytest.raises(ConfigError, match="muito curta"):
        carregar_segredo({"REQUEST_STATE_SECRET": "curta"})
    with pytest.raises(ConfigError):
        criar_seguranca({})


def test_processo_nao_sobe_sem_o_segredo():
    env = {k: v for k, v in os.environ.items() if k != "REQUEST_STATE_SECRET"}
    p = subprocess.run([sys.executable, "-m", "servidor_mcp"], cwd=SERVIDOR_DIR, env=env,
                       capture_output=True, text=True, timeout=30)
    assert p.returncode != 0
    assert "REQUEST_STATE_SECRET" in p.stderr and "secrets.token_hex(32)" in p.stderr
    assert "Traceback" not in p.stderr


@pytest.mark.parametrize("valor,ok", [("300", True), ("600", True), ("1800", True), ("299", False), ("1801", False), ("abc", False)])
def test_ttl_configuravel_dentro_de_5_a_30_minutos(valor, ok):
    env = {"REQUEST_STATE_TTL_SECONDS": valor}
    if ok:
        assert carregar_ttl(env) == float(valor)
    else:
        with pytest.raises(ConfigError):
            carregar_ttl(env)


def test_ttl_padrao_dentro_da_faixa():
    assert 300 <= carregar_ttl({}) <= 1800
