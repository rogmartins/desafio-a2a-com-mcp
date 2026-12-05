import json
import subprocess
import sys
from pathlib import Path

import pytest

from agente.mcp_client import McpClient
from agente.politica import PoliticaInvalida, extrair_versao, ler_versao
from agente.reserva import AgenteError, executar

AGENTE_DIR = Path(__file__).resolve().parents[1]


def h(hora, dia="2026-11-03"):
    return f"{dia}T{hora}:00-03:00"


def pedido(sala="sala-aquario", ini=h("09:00"), fim=h("10:00"), resp="Doc"):
    return {"sala": sala, "inicio": ini, "fim": fim, "responsavel": resp}


CONFLITO = pedido("sala-garagem", h("14:00"), h("15:00"), "Marty")  # choca com res-0001


def metodos(servidor):
    return [r["method"] for r in servidor.requests()]


# --- descoberta e resource ---------------------------------------------------------

def test_descoberta_e_resource_antes_do_primeiro_tools_call(servidor, client):
    executar(client, pedido())
    ordem = metodos(servidor)  # visto pelo SERVIDOR, nao so pelo cliente
    assert ordem[0] == "tools/list"
    assert "resources/read" in ordem
    assert ordem.index("tools/list") < ordem.index("tools/call")
    assert ordem.index("resources/read") < ordem.index("tools/call")
    assert ordem.count("tools/call") == 1


def test_descoberta_usa_o_que_o_servidor_oferece(client):
    with pytest.raises(AgenteError, match="nao oferece"):
        from agente.reserva import descobrir_tool

        descobrir_tool(client, "tool_que_nao_existe")


def test_argumentos_sao_montados_pelo_input_schema_descoberto(client):
    from agente.reserva import descobrir_tool, montar_argumentos

    tool = descobrir_tool(client, "reservar_sala")
    assert montar_argumentos(tool, {**pedido(), "lixo": "x"}) == pedido()
    with pytest.raises(AgenteError, match="obrigatorios ausentes"):
        montar_argumentos(tool, {"sala": "sala-aquario"})


def test_leitura_do_resource_extrai_a_versao(client):
    assert ler_versao(client) == "2026-11-01"


@pytest.mark.parametrize("texto,esperado", [("versao: 2026-11-01\n\n- x", "2026-11-01"), ("versao:   2027-01-02  ", "2027-01-02")])
def test_extrair_versao(texto, esperado):
    assert extrair_versao(texto) == esperado


@pytest.mark.parametrize("texto", ["", "sem versao aqui", "versao:", "- versao: 1"])
def test_extrair_versao_invalida(texto):
    with pytest.raises(PoliticaInvalida):
        extrair_versao(texto)


# --- requests: headers e _meta -------------------------------------------------------

def test_todo_request_leva_headers_e_meta_obrigatorios(client):
    executar(client, pedido())
    assert client.historico
    for r in client.historico:
        assert r.headers["Content-Type"] == "application/json"
        assert r.headers["Accept"] == "application/json, text/event-stream"
        assert r.headers["MCP-Protocol-Version"] == "2026-07-28"
        assert r.headers["Mcp-Method"] == r.body["method"]
        meta = r.body["params"]["_meta"]
        assert meta["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
        assert meta["io.modelcontextprotocol/clientCapabilities"] == {"elicitation": {"form": {}}}
        assert "traceparent" not in meta
    por_metodo = {r.body["method"]: r for r in client.historico}
    assert por_metodo["tools/call"].headers["Mcp-Name"] == "reservar_sala"
    assert por_metodo["resources/read"].headers["Mcp-Name"] == "politica://uso"
    assert "Mcp-Name" not in por_metodo["tools/list"].headers


def test_traceparent_opcional_entra_no_meta(servidor):
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    with McpClient(url=servidor.url, traceparent=tp) as c:
        executar(c, pedido())
    assert all(r.body["params"]["_meta"]["traceparent"] == tp for r in c.historico)
    assert {r["traceparent"] for r in servidor.requests()} == {tp}


# --- reserva ----------------------------------------------------------------------------

def test_reserva_em_intervalo_livre_completa(client):
    d = executar(client, pedido())
    assert d.pausa is None and not d.is_error and d.reservado
    assert d.politica_versao == "2026-11-01"
    assert d.resultado["structuredContent"] == {
        "reserva": "res-0003", "reservado": True, "sala": "sala-aquario",
        "inicio": h("09:00"), "fim": h("10:00"), "responsavel": "Doc", "politica": "2026-11-01", "motivo": None,
    }


def test_erro_de_execucao_e_devolvido_sem_pausa(client):
    d = executar(client, pedido(sala="sala-delorean"))
    assert d.is_error and "Sala inexistente: sala-delorean" in d.resumo()["erro"]


def test_conflito_dispara_input_required_e_agente_completa_com_escolha(servidor, client):
    d = executar(client, CONFLITO, escolha="sala-fusca")
    assert d.pausa is not None
    assert d.pausa.alternativas == ["sala-fusca", "sala-mirante"]  # ordem do servidor, sem reordenar
    assert d.pausa.mensagem
    assert d.reservado and d.resultado["structuredContent"]["sala"] == "sala-fusca"
    # a reserva existe no servidor
    c = client.call_tool("consultar_disponibilidade", {"sala": "sala-fusca", "inicio": h("14:00"), "fim": h("15:00")})
    assert c["structuredContent"]["livre"] is False


def test_retry_usa_id_novo_mesma_chave_e_request_state_intacto(servidor, client):
    d = executar(client, CONFLITO, escolha="sala-mirante")
    chamadas = [r for r in client.historico if r.body["method"] == "tools/call"]
    assert len(chamadas) == 2
    inicial, retry = chamadas
    assert retry.id != inicial.id
    assert "inputResponses" not in inicial.body["params"]
    params = retry.body["params"]
    assert list(params["inputResponses"]) == [d.pausa.chave]
    assert params["inputResponses"][d.pausa.chave] == {"action": "accept", "content": {"sala": "sala-mirante"}}
    assert params["requestState"] == d.pausa.request_state  # ecoado sem modificacao
    assert params["arguments"] == inicial.body["params"]["arguments"]
    # confirmado pelo lado do servidor: ids distintos nos dois tools/call
    ids = [r["id"] for r in servidor.requests() if r["method"] == "tools/call"]
    assert len(ids) == 2 and ids[0] != ids[1]


def test_recusar_completa_sem_reservar(client):
    d = executar(client, CONFLITO, escolha="recusar")
    assert not d.is_error and not d.reservado
    assert d.resultado["structuredContent"]["motivo"]
    assert [r for r in client.historico if r.body["method"] == "tools/call"][1].body["params"]["inputResponses"][d.pausa.chave] == {"action": "decline"}
    for sala in ("sala-fusca", "sala-mirante"):
        c = client.call_tool("consultar_disponibilidade", {"sala": sala, "inicio": h("14:00"), "fim": h("15:00")})
        assert c["structuredContent"]["livre"] is True


def test_escolha_fora_das_alternativas_nao_chega_a_ser_enviada(client):
    with pytest.raises(AgenteError, match="fora das alternativas"):
        executar(client, CONFLITO, escolha="sala-porao")
    assert len([r for r in client.historico if r.body["method"] == "tools/call"]) == 1  # so o inicial


def test_escolha_interativa_quando_nao_informada(client):
    vistas = []

    def perguntar(pausa):
        vistas.append(pausa.alternativas)
        return "sala-fusca"

    d = executar(client, CONFLITO, escolher=perguntar)
    assert vistas == [["sala-fusca", "sala-mirante"]] and d.reservado


def test_sem_escolha_e_sem_interacao_e_erro(client):
    with pytest.raises(AgenteError, match="nenhuma foi informada"):
        executar(client, CONFLITO)


def test_nao_ha_callback_de_elicitation_nem_sdk_mcp():
    fontes = "\n".join(p.read_text() for p in (AGENTE_DIR / "agente").glob("*.py"))
    assert "import mcp" not in fontes and "from mcp" not in fontes
    assert "elicitation_callback" not in fontes and "servidor_mcp" not in fontes


def test_determinismo_mesmo_pedido_mesma_escolha_mesmo_resultado(novo_servidor):
    """Duas execucoes independentes (servidores limpos) com os mesmos argumentos: desfechos identicos."""
    desfechos = []
    for _ in range(2):
        with novo_servidor() as srv, McpClient(url=srv.url) as c:
            desfechos.append(executar(c, CONFLITO, escolha="sala-fusca").resumo())
    assert desfechos[0] == desfechos[1]
    assert desfechos[0]["resultado"]["sala"] == "sala-fusca"


# --- CLI -------------------------------------------------------------------------------------

def rodar_cli(servidor, *args, entrada=None):
    return subprocess.run(
        [sys.executable, "-m", "agente", "--url", servidor.url, *args],
        cwd=AGENTE_DIR, capture_output=True, text=True, input=entrada, timeout=60,
    )


def reservar_args(p, escolha=None):
    a = ["reservar", "--sala", p["sala"], "--inicio", p["inicio"], "--fim", p["fim"], "--responsavel", p["responsavel"]]
    return a + (["--escolha", escolha] if escolha else [])


def test_cli_reserva_livre(servidor):
    r = rodar_cli(servidor, *reservar_args(pedido()))
    assert r.returncode == 0, r.stderr
    saida = json.loads(r.stdout)
    assert saida["politica"] == "2026-11-01" and saida["resultado"]["reserva"] == "res-0003"


def test_cli_conflito_com_escolha(servidor):
    r = rodar_cli(servidor, *reservar_args(CONFLITO, "sala-mirante"))
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["resultado"]["sala"] == "sala-mirante"
    assert "alternativas: sala-fusca, sala-mirante" in r.stderr


def test_cli_recusar(servidor):
    r = rodar_cli(servidor, *reservar_args(CONFLITO, "recusar"))
    assert r.returncode == 0
    assert json.loads(r.stdout)["resultado"]["reservado"] is False


def test_cli_pergunta_a_escolha_via_stdin(servidor):
    r = rodar_cli(servidor, *reservar_args(CONFLITO), entrada="sala-fusca\n")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["resultado"]["sala"] == "sala-fusca"
    assert "Alternativas: sala-fusca, sala-mirante" in r.stderr


def test_cli_erro_de_execucao_sai_com_1(servidor):
    r = rodar_cli(servidor, *reservar_args(pedido(sala="sala-delorean")))
    assert r.returncode == 1
    assert "Sala inexistente: sala-delorean" in json.loads(r.stdout)["erro"]


def test_cli_servidor_fora_do_ar_sai_com_2():
    r = subprocess.run([sys.executable, "-m", "agente", "--url", "http://127.0.0.1:9/mcp", *reservar_args(pedido())],
                       cwd=AGENTE_DIR, capture_output=True, text=True, timeout=60)
    assert r.returncode == 2 and "erro de protocolo" in r.stderr
