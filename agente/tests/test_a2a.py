"""Servidor A2A: Agent Card, SendMessage, GetTask e maquina de estados.

Duas camadas: com executor falso (rapido, isola a mecanica do A2A) e ponta a ponta
com o servidor MCP real (subprocess do conftest).
"""

import json

import pytest
from starlette.testclient import TestClient

from agente import config
from agente.a2a import tasks as T
from agente.a2a.executor import MSG_PAUSA_NAO_IMPLEMENTADA, Desfecho, executar_pedido
from agente.a2a.pedido import PedidoInvalido, parse_pedido
from agente.a2a.server import A2AApp, build_app


def h(hora, dia="2026-11-03"):
    return f"{dia}T{hora}:00-03:00"


def texto_pedido(sala="sala-aquario", ini=h("09:00"), fim=h("10:00"), resp="Doc"):
    return f"reservar sala={sala} inicio={ini} fim={fim} responsavel={resp}"


def send(client, texto, task_id=None, rid=1, headers=None):
    msg = {"messageId": "msg-teste", "role": "ROLE_USER", "parts": [{"text": texto}]}
    if task_id:
        msg["taskId"] = task_id
    return client.post("/a2a", json={"jsonrpc": "2.0", "id": rid, "method": "SendMessage", "params": {"message": msg}},
                       headers=headers or {}).json()


def get(client, task_id, rid=2):
    return client.post("/a2a", json={"jsonrpc": "2.0", "id": rid, "method": "GetTask", "params": {"id": task_id}}).json()


def status_texto(task):
    return " ".join(p["text"] for p in task["status"]["message"]["parts"])


@pytest.fixture
def ponta_a_ponta(servidor, monkeypatch):
    """A2A de verdade -> cliente MCP -> servidor MCP real."""
    monkeypatch.setattr(config, "MCP_URL", servidor.url)
    with TestClient(build_app()) as c:
        yield c


# --- Agent Card ------------------------------------------------------------------------

def test_agent_card():
    with TestClient(build_app()) as c:
        r = c.get("/.well-known/agent-card.json")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    card = r.json()
    assert card["name"] == "Central de Salas"
    assert card["version"] == "1.0.0"
    assert card["provider"]["organization"] == "Hill Valley Tech"
    (iface,) = card["supportedInterfaces"]
    assert iface == {"url": "http://localhost:7300/a2a", "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
    assert card["capabilities"] == {"streaming": False, "pushNotifications": False, "extendedAgentCard": False}
    assert card["defaultInputModes"] == card["defaultOutputModes"] == ["text/plain"]
    (skill,) = card["skills"]
    assert skill["id"] == "reservar-sala" and skill["name"] and skill["description"]
    assert skill["inputModes"] == skill["outputModes"] == ["text/plain"]
    assert skill["examples"] and skill["examples"][0].startswith("reservar sala=")


def test_agent_card_tem_o_mesmo_formato_do_exemplo_do_enunciado():
    from pathlib import Path

    exemplo = json.loads((Path(__file__).resolve().parents[2] / "exemplos/wire/07-a2a-agent-card.json").read_text())
    esperado = exemplo["response"]["body"]
    with TestClient(build_app()) as c:
        card = c.get("/.well-known/agent-card.json").json()
    esperado["supportedInterfaces"][0]["url"] = card["supportedInterfaces"][0]["url"]  # so a URL e parametrizavel
    assert card == esperado


def test_url_do_card_e_parametrizavel(monkeypatch):
    from agente.a2a.card import agent_card

    monkeypatch.setattr(config, "A2A_PUBLIC_URL", "http://agente.interno:9000/a2a")
    assert agent_card()["supportedInterfaces"][0]["url"] == "http://agente.interno:9000/a2a"


# --- parsing do pedido --------------------------------------------------------------------

def test_parse_pedido_valido_com_responsavel_com_espacos():
    p = parse_pedido(texto_pedido(resp="George McFly"))
    assert (p.sala, p.inicio, p.fim, p.responsavel) == ("sala-aquario", h("09:00"), h("10:00"), "George McFly")


@pytest.mark.parametrize(
    "texto",
    [
        "",
        "   ",
        "oi, quero uma sala",
        "reservar sala=sala-aquario",
        f"reservar inicio={h('09:00')} sala=sala-aquario fim={h('10:00')} responsavel=Doc",  # ordem trocada
        f"reservar sala=sala-aquario inicio={h('09:00')} fim={h('10:00')}",  # sem responsavel
        f"reservar sala= inicio={h('09:00')} fim={h('10:00')} responsavel=Doc",  # sala vazia
        f"reservar sala=sala-aquario inicio={h('09:00')} fim={h('10:00')} responsavel=",
        f"Reservar sala=sala-aquario inicio={h('09:00')} fim={h('10:00')} responsavel=Doc",
        f"reservar  sala=sala-aquario inicio={h('09:00')} fim={h('10:00')} responsavel=Doc",  # espaco duplo
        "escolha=sala-fusca",
    ],
)
def test_parse_pedido_malformado(texto):
    with pytest.raises(PedidoInvalido, match="formato esperado"):
        parse_pedido(texto)


def test_mensagem_malformada_devolve_erro_claro_sem_criar_task():
    store = T.TaskStore()
    with TestClient(build_app(store=store)) as c:
        r = send(c, "quero reservar a garagem amanha")
    assert r["error"]["code"] == -32602
    assert "reservar sala=<id> inicio=<iso8601> fim=<iso8601> responsavel=<nome>" in r["error"]["message"]
    assert "result" not in r and not store._tasks


@pytest.mark.parametrize("params", [{}, {"message": "texto"}, {"message": {"parts": []}}, {"message": {"parts": [{"text": "a"}, {"text": "b"}]}}])
def test_message_invalida_e_erro_nao_crash(params):
    with TestClient(build_app()) as c:
        r = c.post("/a2a", json={"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": params}).json()
    assert r["error"]["code"] == -32602 and r["id"] == 1


# --- JSON-RPC ------------------------------------------------------------------------------

def test_erros_jsonrpc():
    with TestClient(build_app()) as c:
        assert c.post("/a2a", content=b"{nao e json").json()["error"]["code"] == -32700
        assert c.post("/a2a", json=[1, 2]).json()["error"]["code"] == -32600
        assert c.post("/a2a", json={"jsonrpc": "1.0", "id": 1, "method": "GetTask"}).json()["error"]["code"] == -32600
        r = c.post("/a2a", json={"jsonrpc": "2.0", "id": 9, "method": "CancelTask", "params": {}}).json()
        assert r["error"]["code"] == -32601 and r["id"] == 9
        assert c.post("/a2a", json={"jsonrpc": "2.0", "id": 1, "method": "GetTask", "params": {}}).json()["error"]["code"] == -32602


def test_get_task_desconhecida():
    with TestClient(build_app()) as c:
        assert get(c, "task-nao-existe")["error"]["code"] == -32001


def test_id_do_request_e_ecoado():
    with TestClient(build_app(executor=lambda p, t: Desfecho(False, "x"))) as c:
        assert send(c, texto_pedido(), rid="abc-123")["id"] == "abc-123"


# --- maquina de estados (executor falso) --------------------------------------------------

def test_task_passa_por_submitted_working_e_termina():
    store = T.TaskStore()
    vistos = []

    def executor(pedido, traceparent):
        # Enquanto o MCP e chamado, a Task esta WORKING e ja visivel por GetTask.
        (task,) = store._tasks.values()
        vistos.append(task.estado)
        with TestClient(app) as outro:
            vistos.append(get(outro, task.id)["result"]["task"]["status"]["state"])
        return Desfecho(True, "Reserva res-0001 confirmada na sala-aquario.", json.dumps({"reserva": "res-0001"}))

    app = build_app(executor=executor, store=store)
    with TestClient(app) as c:
        r = send(c, texto_pedido())
    assert vistos == [T.WORKING, T.WORKING]
    (task,) = store._tasks.values()
    assert task.transicoes == [T.SUBMITTED, T.WORKING, T.COMPLETED]
    assert r["result"]["task"]["status"]["state"] == T.COMPLETED


def test_transicoes_invalidas_sao_recusadas():
    t = T.Task(id="t", context_id="c")
    with pytest.raises(T.TransicaoInvalida):
        t.transitar(T.COMPLETED)  # SUBMITTED -> COMPLETED nao existe
    t.transitar(T.WORKING)
    t.transitar(T.FAILED, "x")
    for novo in (T.WORKING, T.COMPLETED, T.CANCELED, T.INPUT_REQUIRED):
        with pytest.raises(T.TransicaoInvalida):
            t.transitar(novo)  # terminal e definitivo


def test_excecao_do_executor_vira_task_failed():
    def quebra(p, t):
        raise RuntimeError("segredo interno")

    with TestClient(build_app(executor=quebra)) as c:
        task = send(c, texto_pedido())["result"]["task"]
    assert task["status"]["state"] == T.FAILED
    assert "segredo interno" not in json.dumps(task)


def test_traceparent_do_cliente_a2a_chega_ao_executor():
    recebido = []

    def executor(pedido, traceparent):
        recebido.append(traceparent)
        return Desfecho(False, "x")

    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    with TestClient(build_app(executor=executor)) as c:
        send(c, texto_pedido(), headers={"traceparent": tp})
        send(c, texto_pedido())
    assert recebido == [tp, None]


# --- ponta a ponta com o servidor MCP real -------------------------------------------------

def test_sala_livre_completa_com_artifact(ponta_a_ponta):
    c = ponta_a_ponta
    r = send(c, texto_pedido())
    task = r["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_COMPLETED"
    assert task["id"].startswith("task-") and task["contextId"].startswith("ctx-")
    assert status_texto(task) == "Reserva res-0003 confirmada na sala-aquario."
    (art,) = task["artifacts"]
    assert art["name"] == "reserva" and art["artifactId"].startswith("art-")
    assert json.loads(art["parts"][0]["text"]) == {
        "reserva": "res-0003", "sala": "sala-aquario", "inicio": h("09:00"), "fim": h("10:00"),
        "responsavel": "Doc", "politica": "2026-11-01",
    }
    # historico: mensagem do usuario e a resposta do agente
    assert [m["role"] for m in task["history"]] == ["ROLE_USER", "ROLE_AGENT"]
    assert task["history"][0]["parts"][0]["text"] == texto_pedido()
    # GetTask reflete exatamente o mesmo
    assert get(c, task["id"])["result"]["task"] == task


def test_sala_inexistente_falha_com_a_mensagem_da_tool(ponta_a_ponta):
    c = ponta_a_ponta
    task = send(c, texto_pedido(sala="sala-delorean"))["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_FAILED"
    assert "Sala inexistente: sala-delorean" in status_texto(task)
    assert "Sala inexistente: sala-delorean" in task["history"][-1]["parts"][0]["text"]  # visivel no historico
    assert task["artifacts"] == []
    got = get(c, task["id"])["result"]["task"]
    assert got["status"]["state"] == "TASK_STATE_FAILED" and got["artifacts"] == []
    assert "Sala inexistente: sala-delorean" in status_texto(got)


@pytest.mark.parametrize(
    "ini,fim,mensagem",
    [
        (h("07:00"), h("08:00"), "Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00"),
        (h("09:00"), h("12:00"), "Duracao acima do limite: a politica permite no maximo 2 horas"),
        (h("10:00"), h("09:00"), "Intervalo invalido: fim deve ser posterior a inicio"),
    ],
)
def test_demais_erros_de_execucao_da_tool_falham_a_task(ponta_a_ponta, ini, fim, mensagem):
    task = send(ponta_a_ponta, texto_pedido(ini=ini, fim=fim))["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_FAILED" and mensagem in status_texto(task)


def test_conflito_falha_com_mensagem_temporaria(ponta_a_ponta):
    # ATENCAO: comportamento TEMPORARIO da Etapa 6. Na Etapa 7 o conflito passa a pausar a
    # Task em TASK_STATE_INPUT_REQUIRED (ponte com o input_required do MCP); este teste muda.
    c = ponta_a_ponta
    task = send(c, texto_pedido(sala="sala-garagem", ini=h("14:00"), fim=h("15:00"), resp="Marty"))["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_FAILED"
    assert status_texto(task) == MSG_PAUSA_NAO_IMPLEMENTADA == "Pausa/MRTR ainda nao implementada nesta etapa"
    assert task["artifacts"] == []
    got = get(c, task["id"])["result"]["task"]
    assert got["status"]["state"] == "TASK_STATE_FAILED" and status_texto(got) == MSG_PAUSA_NAO_IMPLEMENTADA


def test_conflito_nao_cria_reserva(ponta_a_ponta):
    c = ponta_a_ponta
    send(c, texto_pedido(sala="sala-garagem", ini=h("14:00"), fim=h("15:00")))
    # a sala alternativa continua livre: nada foi reservado pelo agente
    livre = send(c, texto_pedido(sala="sala-fusca", ini=h("14:00"), fim=h("15:00")))["result"]["task"]
    assert livre["status"]["state"] == "TASK_STATE_COMPLETED"


@pytest.mark.parametrize("sala,ini,fim", [("sala-aquario", h("09:00"), h("10:00")), ("sala-delorean", h("09:00"), h("10:00")), ("sala-garagem", h("14:00"), h("15:00"))])
def test_send_message_em_task_terminal_e_recusado(ponta_a_ponta, sala, ini, fim):
    c = ponta_a_ponta
    task = send(c, texto_pedido(sala, ini, fim))["result"]["task"]  # COMPLETED, FAILED e FAILED
    r = send(c, "escolha=sala-mirante", task_id=task["id"])
    assert r["error"]["code"] == -32004 and "terminal" in r["error"]["message"]
    assert "result" not in r
    # a Task nao mudou
    assert get(c, task["id"])["result"]["task"] == task


def test_send_message_em_task_inexistente(ponta_a_ponta):
    assert send(ponta_a_ponta, "escolha=x", task_id="task-fantasma")["error"]["code"] == -32001


def test_task_canceled_tambem_e_terminal():
    store = T.TaskStore()
    task = store.criar({"messageId": "m", "role": "ROLE_USER", "parts": [{"text": "x"}]})
    task.transitar(T.WORKING)
    task.transitar(T.CANCELED, "cancelada")
    with TestClient(build_app(store=store)) as c:
        r = send(c, "escolha=sala-mirante", task_id=task.id)
        assert r["error"]["code"] == -32004
        assert get(c, task.id)["result"]["task"]["status"]["state"] == "TASK_STATE_CANCELED"


def test_get_task_funciona_para_varias_tasks(ponta_a_ponta):
    c = ponta_a_ponta
    a = send(c, texto_pedido())["result"]["task"]
    b = send(c, texto_pedido(sala="sala-delorean"))["result"]["task"]
    assert a["id"] != b["id"] and a["contextId"] != b["contextId"]
    assert get(c, a["id"])["result"]["task"]["status"]["state"] == "TASK_STATE_COMPLETED"
    assert get(c, b["id"])["result"]["task"]["status"]["state"] == "TASK_STATE_FAILED"


def test_servidor_mcp_fora_do_ar_falha_a_task_com_mensagem_clara(monkeypatch):
    monkeypatch.setattr(config, "MCP_URL", "http://127.0.0.1:9/mcp")
    with TestClient(build_app()) as c:
        task = send(c, texto_pedido())["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_FAILED"
    assert "Falha ao falar com o servidor MCP" in status_texto(task)
