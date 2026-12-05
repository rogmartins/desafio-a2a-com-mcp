"""reservar_sala (caminho feliz). Cada teste usa um servidor novo: reservar muda o estado."""

import json

import pytest
from starlette.testclient import TestClient

from servidor_mcp.server import build_app

from .conftest import META_OK


def h(hora, dia="2026-11-03"):
    return f"{dia}T{hora}:00-03:00"


@pytest.fixture
def chamar():
    with TestClient(build_app(), base_url="http://127.0.0.1:7301") as c:

        def _chamar(tool, **args):
            r = c.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                      "params": {"name": tool, "arguments": args, "_meta": META_OK}},
                headers={"Accept": "application/json, text/event-stream",
                         "MCP-Protocol-Version": "2026-07-28",
                         "Mcp-Method": "tools/call", "Mcp-Name": tool},
            )
            assert r.status_code == 200
            return r.json()["result"]

        yield _chamar


def reservar(chamar, sala="sala-aquario", inicio=h("09:00"), fim=h("10:00"), responsavel="Doc"):
    return chamar("reservar_sala", sala=sala, inicio=inicio, fim=fim, responsavel=responsavel)


def texto(r):
    return " ".join(c["text"] for c in r["content"] if c["type"] == "text")


def test_input_schema_e_output_schema(client):
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {"_meta": META_OK}},
        headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2026-07-28",
                 "Mcp-Method": "tools/list"},
    )
    tool = {t["name"]: t for t in r.json()["result"]["tools"]}["reservar_sala"]
    assert tool["inputSchema"]["type"] == "object"
    assert set(tool["inputSchema"]["properties"]) == {"sala", "inicio", "fim", "responsavel"}
    assert set(tool["inputSchema"]["required"]) == {"sala", "inicio", "fim", "responsavel"}
    assert tool["outputSchema"]["type"] == "object"


def test_reserva_em_intervalo_livre(chamar):
    r = reservar(chamar)
    assert r["isError"] is False
    esperado = {
        "reserva": "res-0003",  # reservas.json termina em res-0002
        "reservado": True,
        "sala": "sala-aquario",
        "inicio": h("09:00"),
        "fim": h("10:00"),
        "responsavel": "Doc",
        "politica": "2026-11-01",
        "motivo": None,
    }
    assert r["structuredContent"] == esperado
    assert json.loads(texto(r)) == esperado


def test_reserva_aparece_como_conflito_na_consulta(chamar):
    reservar(chamar)
    c = chamar("consultar_disponibilidade", sala="sala-aquario", inicio=h("09:00"), fim=h("10:00"))
    assert c["structuredContent"] == {
        "sala": "sala-aquario",
        "livre": False,
        "conflitos": [{"id": "res-0003", "inicio": h("09:00"), "fim": h("10:00"), "responsavel": "Doc"}],
    }


def test_ids_sequenciais_em_salas_diferentes(chamar):
    a = reservar(chamar, sala="sala-aquario", responsavel="Doc")
    b = reservar(chamar, sala="sala-mirante", responsavel="Marty")
    c = reservar(chamar, sala="sala-porao", responsavel="Jennifer")
    assert [x["structuredContent"]["reserva"] for x in (a, b, c)] == ["res-0003", "res-0004", "res-0005"]


def test_conflito_devolve_erro_temporario_e_nao_cria_reserva(chamar):
    r = reservar(chamar, sala="sala-garagem", inicio=h("14:00"), fim=h("15:00"), responsavel="Biff")
    assert r["isError"] is True
    assert "Conflito de horario" in texto(r)
    c = chamar("consultar_disponibilidade", sala="sala-garagem", inicio=h("14:00"), fim=h("15:00"))
    assert [x["id"] for x in c["structuredContent"]["conflitos"]] == ["res-0001"]


def test_conflito_nao_consome_id(chamar):
    reservar(chamar, sala="sala-garagem", inicio=h("14:00"), fim=h("15:00"))  # conflito
    ok = reservar(chamar)
    assert ok["structuredContent"]["reserva"] == "res-0003"


def test_segunda_reserva_no_mesmo_horario_conflita(chamar):
    assert reservar(chamar)["isError"] is False
    assert reservar(chamar, responsavel="Marty")["isError"] is True


# --- mesmas validacoes e mensagens da consultar_disponibilidade -------------------

@pytest.mark.parametrize(
    "args,mensagem",
    [
        (dict(sala="sala-delorean"), "Sala inexistente: sala-delorean"),
        (dict(inicio=h("07:00"), fim=h("08:00")),
         "Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00"),
        (dict(inicio=h("19:00"), fim=h("21:00")),
         "Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00"),
        (dict(inicio=h("09:00"), fim=h("12:00")),
         "Duracao acima do limite: a politica permite no maximo 2 horas"),
        (dict(inicio=h("10:00"), fim=h("09:00")),
         "Intervalo invalido: fim deve ser posterior a inicio"),
        (dict(inicio=h("10:00"), fim=h("10:00")),
         "Intervalo invalido: fim deve ser posterior a inicio"),
        # prioridade: sala > janela > duracao > intervalo
        (dict(sala="sala-delorean", inicio=h("10:00"), fim=h("09:00")), "Sala inexistente: sala-delorean"),
        (dict(inicio=h("07:00"), fim=h("12:00")),
         "Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00"),
    ],
)
def test_erros_de_validacao_iguais_aos_da_consulta(chamar, args, mensagem):
    r = reservar(chamar, **args)
    assert r["isError"] is True
    assert mensagem in texto(r)
    # mesmo texto que a consulta devolve para os mesmos argumentos
    consulta_args = {"sala": "sala-aquario", "inicio": h("09:00"), "fim": h("10:00"), **args}
    consulta_args.pop("responsavel", None)
    assert texto(chamar("consultar_disponibilidade", **consulta_args)) == texto(r).replace(
        "reservar_sala", "consultar_disponibilidade"
    )


def test_erro_de_validacao_nao_cria_reserva(chamar):
    reservar(chamar, inicio=h("10:00"), fim=h("09:00"))
    assert reservar(chamar)["structuredContent"]["reserva"] == "res-0003"
