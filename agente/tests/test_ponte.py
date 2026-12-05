"""A ponte: `input_required` do MCP <-> Task A2A em INPUT_REQUIRED, com o requestState guardado por Task."""

import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from starlette.testclient import TestClient

from agente import config
from agente.a2a import tasks as T
from agente.a2a.executor import PausaMcp, linha_alternativas
from agente.a2a.server import A2AApp
from agente.mcp_client import McpClient

from .test_a2a import get, h, send, status_texto, texto_pedido

GARAGEM = texto_pedido("sala-garagem", h("14:00"), h("15:00"), "Marty")  # conflita com res-0001
FUSCA = texto_pedido("sala-fusca", h("16:00"), h("17:00"), "Lorraine")  # conflita com res-0002
LINHA_GARAGEM = "alternativas: sala-fusca, sala-mirante"
TP = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"


@pytest.fixture
def a2a(servidor, monkeypatch):
    """Agente A2A real -> cliente MCP -> servidor MCP real. Espia o que o agente manda ao MCP."""
    monkeypatch.setattr(config, "MCP_URL", servidor.url)
    chamadas = []
    original = McpClient.call_tool

    def espiao(self, name, arguments, **extra):
        res = original(self, name, arguments, **extra)
        chamadas.append(SimpleNamespace(name=name, arguments=arguments, extra=extra, result=res))
        return res

    monkeypatch.setattr(McpClient, "call_tool", espiao)
    app = A2AApp()
    with TestClient(app.build()) as c:
        yield SimpleNamespace(c=c, app=app, servidor=servidor, chamadas=chamadas)


def pausar(a2a, texto=GARAGEM, headers=None):
    task = send(a2a.c, texto, headers=headers)["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_INPUT_REQUIRED", task
    return task


def tools_call_ids(servidor):
    return [r["id"] for r in servidor.requests() if r["method"] == "tools/call"]


# --- pausa ----------------------------------------------------------------------------------

def test_conflito_pausa_a_task_com_a_linha_de_alternativas(a2a):
    task = pausar(a2a)
    assert status_texto(task) == LINHA_GARAGEM  # byte a byte, na ordem do enum
    assert task["status"]["message"]["parts"] == [{"text": LINHA_GARAGEM}]
    assert task["artifacts"] == []
    assert [m["role"] for m in task["history"]] == ["ROLE_USER", "ROLE_AGENT"]
    assert task["history"][1]["parts"][0]["text"] == LINHA_GARAGEM
    assert get(a2a.c, task["id"])["result"]["task"] == task  # GetTask enxerga a pausa
    assert a2a.app.store.obter(task["id"]).transicoes == [T.SUBMITTED, T.WORKING, T.INPUT_REQUIRED]


def test_linha_de_alternativas_formato():
    assert linha_alternativas(["a"]) == "alternativas: a"
    assert linha_alternativas(["a", "b", "c"]) == "alternativas: a, b, c"


def test_o_agente_guarda_o_request_state_por_task(a2a):
    task = pausar(a2a)
    pausa = a2a.app.pausas.obter(task["id"])
    assert isinstance(pausa, PausaMcp)
    mcp_resp = a2a.chamadas[0].result
    assert pausa.request_state == mcp_resp["requestState"]  # guardado como veio
    assert [pausa.chave] == list(mcp_resp["inputRequests"])
    assert pausa.alternativas == ["sala-fusca", "sala-mirante"]
    assert "request_state=<opaco>" in repr(pausa) and pausa.request_state not in repr(pausa)


# --- continuacao -----------------------------------------------------------------------------

def test_escolha_valida_conclui_na_sala_escolhida(a2a):
    task = pausar(a2a)
    r = send(a2a.c, "escolha=sala-fusca", task_id=task["id"])
    final = r["result"]["task"]
    assert final["status"]["state"] == "TASK_STATE_COMPLETED"
    assert final["id"] == task["id"] and final["contextId"] == task["contextId"]
    assert status_texto(final) == "Reserva res-0003 confirmada na sala-fusca."
    (art,) = final["artifacts"]
    assert art["name"] == "reserva"
    assert json.loads(art["parts"][0]["text"]) == {
        "reserva": "res-0003", "sala": "sala-fusca", "inicio": h("14:00"), "fim": h("15:00"),
        "responsavel": "Marty", "politica": "2026-11-01",
    }
    # historico completo: pedido, pausa, escolha, conclusao
    assert [m["parts"][0]["text"] for m in final["history"]] == [GARAGEM, LINHA_GARAGEM, "escolha=sala-fusca", status_texto(final)]
    assert a2a.app.store.obter(task["id"]).transicoes == [T.SUBMITTED, T.WORKING, T.INPUT_REQUIRED, T.WORKING, T.COMPLETED]
    assert a2a.app.pausas.obter(task["id"]) is None  # estado da pausa descartado
    assert get(a2a.c, task["id"])["result"]["task"] == final


def test_retry_usa_id_novo_mesma_chave_e_request_state_intacto(a2a):
    task = pausar(a2a)
    send(a2a.c, "escolha=sala-mirante", task_id=task["id"])
    inicial, retry = a2a.chamadas
    resp_inicial = inicial.result
    (chave,) = resp_inicial["inputRequests"]
    # corpo do retry
    assert retry.arguments == inicial.arguments
    assert retry.extra["inputResponses"] == {chave: {"action": "accept", "content": {"sala": "sala-mirante"}}}
    assert retry.extra["requestState"] == resp_inicial["requestState"]  # ecoado sem modificacao
    # id de JSON-RPC novo, confirmado do lado do servidor MCP
    ids = tools_call_ids(a2a.servidor)
    assert len(ids) == 2 and ids[0] != ids[1]
    assert retry.result["structuredContent"]["sala"] == "sala-mirante"


def test_recusar_cancela_a_task(a2a):
    task = pausar(a2a)
    final = send(a2a.c, "escolha=recusar", task_id=task["id"])["result"]["task"]
    assert final["status"]["state"] == "TASK_STATE_CANCELED"
    assert final["artifacts"] == []
    assert a2a.chamadas[1].extra["inputResponses"] == {list(a2a.chamadas[0].result["inputRequests"])[0]: {"action": "decline"}}
    with McpClient(url=a2a.servidor.url) as m:  # nada foi reservado
        for sala in ("sala-fusca", "sala-mirante"):
            c = m.call_tool("consultar_disponibilidade", {"sala": sala, "inicio": h("14:00"), "fim": h("15:00")})
            assert c["structuredContent"]["livre"] is True
    # CANCELED e terminal
    assert send(a2a.c, "escolha=sala-fusca", task_id=task["id"])["error"]["code"] == -32004


def test_escolha_fora_do_enum_mantem_a_pausa_sem_chamar_o_mcp(a2a):
    task = pausar(a2a)
    antes = len(a2a.servidor.requests())
    for ruim in ("escolha=sala-porao", "escolha=sala-garagem", "escolha=SALA-FUSCA", "escolha=sala-fusca,sala-mirante"):
        r = send(a2a.c, ruim, task_id=task["id"])["result"]["task"]
        assert r["status"]["state"] == "TASK_STATE_INPUT_REQUIRED", ruim
        assert status_texto(r) == LINHA_GARAGEM, ruim  # a mesma linha, byte a byte
    assert len(a2a.servidor.requests()) == antes  # nenhum request novo ao MCP
    assert len(a2a.chamadas) == 1
    # a Task segue utilizavel
    final = send(a2a.c, "escolha=sala-fusca", task_id=task["id"])["result"]["task"]
    assert final["status"]["state"] == "TASK_STATE_COMPLETED"
    assert a2a.chamadas[1].extra["requestState"] == a2a.chamadas[0].result["requestState"]


def test_mensagem_de_continuacao_malformada_nao_mexe_na_pausa(a2a):
    task = pausar(a2a)
    antes = len(a2a.servidor.requests())
    for ruim in ("quero a sala fusca", "escolha=", "escolha=a b", "reservar sala=x"):
        r = send(a2a.c, ruim, task_id=task["id"])
        assert r["error"]["code"] == -32602 and "escolha=" in r["error"]["message"], ruim
    assert get(a2a.c, task["id"])["result"]["task"]["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"
    assert len(a2a.servidor.requests()) == antes


def test_escolha_em_task_inexistente_ou_terminal(a2a):
    assert send(a2a.c, "escolha=sala-fusca", task_id="task-fantasma")["error"]["code"] == -32001
    task = pausar(a2a)
    send(a2a.c, "escolha=sala-fusca", task_id=task["id"])
    r = send(a2a.c, "escolha=sala-mirante", task_id=task["id"])  # COMPLETED: definitivo
    assert r["error"]["code"] == -32004
    assert len(a2a.chamadas) == 2  # a segunda escolha nao foi ao MCP


def test_sala_ocupada_entre_a_pausa_e_a_escolha_falha_a_task(a2a):
    task = pausar(a2a)
    with McpClient(url=a2a.servidor.url) as m:  # outro cliente ocupa a sala-fusca nesse meio tempo
        m.call_tool("reservar_sala", {"sala": "sala-fusca", "inicio": h("14:00"), "fim": h("15:00"), "responsavel": "Biff"})
    final = send(a2a.c, "escolha=sala-fusca", task_id=task["id"])["result"]["task"]
    assert final["status"]["state"] == "TASK_STATE_FAILED"
    assert "Conflito de horario" in status_texto(final)
    assert final["artifacts"] == []


# --- o requestState nunca sai do agente ---------------------------------------------------------

def test_request_state_nunca_aparece_em_resposta_a2a(a2a):
    respostas = []
    task = send_json = None

    def guardar(r):
        respostas.append(json.dumps(r, ensure_ascii=False))
        return r

    task = guardar(send(a2a.c, GARAGEM))["result"]["task"]
    guardar(get(a2a.c, task["id"]))
    guardar(send(a2a.c, "escolha=sala-porao", task_id=task["id"]))  # pausa repetida
    guardar(send(a2a.c, "lixo", task_id=task["id"]))  # erro
    guardar(get(a2a.c, task["id"]))
    guardar(send(a2a.c, "escolha=sala-fusca", task_id=task["id"]))  # conclusao
    guardar(send(a2a.c, "escolha=sala-mirante", task_id=task["id"]))  # recusa por terminal
    guardar(get(a2a.c, task["id"]))
    guardar(send(a2a.c, texto_pedido("sala-fantasma")))  # FAILED
    brutas = [a2a.c.get("/.well-known/agent-card.json").text]
    brutas += respostas
    estado = a2a.chamadas[0].result["requestState"]
    assert len(estado) > 100
    for corpo in brutas:
        assert estado not in corpo
        assert estado[:24] not in corpo and estado[-24:] not in corpo  # nem pedacos
        assert "requestState" not in corpo and "inputResponses" not in corpo and "request_state" not in corpo
    # tambem fora do JSON da Task
    wire = json.dumps(a2a.app.store.obter(task["id"]).to_wire())
    assert estado not in wire


# --- estado por Task, isolado -----------------------------------------------------------------------

def test_duas_tasks_pausadas_concluem_cada_uma_com_a_sua_reserva(a2a):
    a = pausar(a2a, FUSCA)  # alternativas: sala-garagem, sala-mirante
    b = pausar(a2a, GARAGEM)  # alternativas: sala-fusca, sala-mirante
    assert status_texto(a) == "alternativas: sala-garagem, sala-mirante"
    assert status_texto(b) == LINHA_GARAGEM
    pa, pb = a2a.app.pausas.obter(a["id"]), a2a.app.pausas.obter(b["id"])
    assert pa.request_state != pb.request_state and pa.chave and pb.chave

    # concluidas fora de ordem
    fb = send(a2a.c, "escolha=sala-mirante", task_id=b["id"])["result"]["task"]
    fa = send(a2a.c, "escolha=sala-garagem", task_id=a["id"])["result"]["task"]
    ra, rb = (json.loads(t["artifacts"][0]["parts"][0]["text"]) for t in (fa, fb))
    assert (fa["status"]["state"], fb["status"]["state"]) == ("TASK_STATE_COMPLETED",) * 2
    assert (ra["sala"], ra["inicio"], ra["responsavel"]) == ("sala-garagem", h("16:00"), "Lorraine")
    assert (rb["sala"], rb["inicio"], rb["responsavel"]) == ("sala-mirante", h("14:00"), "Marty")
    assert ra["reserva"] != rb["reserva"]
    # cada retry levou o requestState da sua propria Task
    por_estado = {c.extra["requestState"]: c for c in a2a.chamadas if "requestState" in c.extra}
    assert por_estado[pa.request_state].arguments["responsavel"] == "Lorraine"
    assert por_estado[pb.request_state].arguments["responsavel"] == "Marty"


def test_continuacoes_concorrentes_nao_trocam_request_state(a2a):
    a = pausar(a2a, FUSCA)
    b = pausar(a2a, GARAGEM)
    pedidos = [(a["id"], "escolha=sala-garagem"), (b["id"], "escolha=sala-mirante")]
    with ThreadPoolExecutor(2) as pool:
        finais = list(pool.map(lambda p: send(a2a.c, p[1], task_id=p[0])["result"]["task"], pedidos))
    assert [f["status"]["state"] for f in finais] == ["TASK_STATE_COMPLETED"] * 2
    salas = [json.loads(f["artifacts"][0]["parts"][0]["text"])["sala"] for f in finais]
    assert salas == ["sala-garagem", "sala-mirante"]


def test_duas_continuacoes_simultaneas_da_mesma_task_so_uma_passa(a2a):
    task = pausar(a2a)
    with ThreadPoolExecutor(2) as pool:
        r = list(pool.map(lambda _: send(a2a.c, "escolha=sala-fusca", task_id=task["id"]), range(2)))
    assert sorted("error" in x for x in r) == [False, True]
    assert len([c for c in a2a.chamadas if "requestState" in c.extra]) == 1  # um unico retry ao MCP


# --- traceparent ------------------------------------------------------------------------------------

def traces(servidor):
    return [r["traceparent"] for r in servidor.requests()]


def test_traceparent_vai_em_todos_os_requests_mcp_da_task(a2a):
    task = pausar(a2a, headers={"traceparent": TP})
    send(a2a.c, "escolha=sala-fusca", task_id=task["id"], headers={"traceparent": TP})
    metodos = [r["method"] for r in a2a.servidor.requests()]
    assert metodos == ["tools/list", "resources/read", "tools/call", "tools/call"]  # descoberta, politica, original, retry
    tps = traces(a2a.servidor)
    assert all(tp != "-" for tp in tps)
    assert {tp.split("-")[1] for tp in tps} == {TRACE}  # mesmo trace-id em TODOS
    assert len({tp.split("-")[2] for tp in tps}) == 4  # span-id novo a cada request
    assert all(tp.startswith("00-") and tp.endswith("-01") and len(tp.split("-")[2]) == 16 for tp in tps)


def test_task_mantem_o_trace_id_se_a_continuacao_nao_manda_header(a2a):
    task = pausar(a2a, headers={"traceparent": TP})
    send(a2a.c, "escolha=sala-fusca", task_id=task["id"])  # sem traceparent
    assert {tp.split("-")[1] for tp in traces(a2a.servidor)} == {TRACE}


def test_trace_id_da_task_nao_muda_com_header_diferente_na_continuacao(a2a):
    outro = "00-" + "ab" * 16 + "-" + "cd" * 8 + "-01"
    task = pausar(a2a, headers={"traceparent": TP})
    send(a2a.c, "escolha=sala-fusca", task_id=task["id"], headers={"traceparent": outro})
    assert {tp.split("-")[1] for tp in traces(a2a.servidor)} == {TRACE}


def test_sem_traceparent_nada_e_inventado(a2a):
    task = pausar(a2a)
    send(a2a.c, "escolha=sala-fusca", task_id=task["id"])
    assert set(traces(a2a.servidor)) == {"-"}


def test_traceparent_malformado_nao_e_propagado(a2a):
    pausar(a2a, headers={"traceparent": "isto-nao-e-traceparent"})
    assert set(traces(a2a.servidor)) == {"-"}


def test_tasks_diferentes_tem_traces_independentes(a2a):
    outro = "00-" + "ab" * 16 + "-" + "cd" * 8 + "-01"
    pausar(a2a, FUSCA, headers={"traceparent": outro})
    pausar(a2a, GARAGEM, headers={"traceparent": TP})
    por_task = [tp.split("-")[1] for tp in traces(a2a.servidor) if tp != "-"]
    assert por_task.count("ab" * 16) == 3 and por_task.count(TRACE) == 3
