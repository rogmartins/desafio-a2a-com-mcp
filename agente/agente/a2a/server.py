"""Servidor A2A: Agent Card + endpoint JSON-RPC 2.0 (`SendMessage`, `GetTask`)."""

from typing import Any, Callable

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import config
from ..mcp_client import trace_id
from . import tasks as T
from .card import agent_card
from .executor import Desfecho, PausaMcp, continuar_pedido, executar_pedido, linha_alternativas
from .pedido import RECUSAR, PedidoInvalido, parse_escolha, parse_pedido

# Erros JSON-RPC
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
# Erros A2A
TASK_NOT_FOUND, UNSUPPORTED_OPERATION = -32001, -32004

Executor = Callable[[Any, str | None], Desfecho]
Continuador = Callable[[PausaMcp, str, str | None], Desfecho]


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def _texto_da_mensagem(message: Any) -> str:
    if not isinstance(message, dict) or not isinstance(message.get("parts"), list):
        raise RpcError(INVALID_PARAMS, "params.message deve ser um objeto com 'parts'")
    textos = [p["text"] for p in message["parts"] if isinstance(p, dict) and isinstance(p.get("text"), str)]
    if len(textos) != 1:
        raise RpcError(INVALID_PARAMS, "a mensagem deve ter exatamente uma parte de texto")
    return textos[0]


class A2AApp:
    def __init__(
        self,
        executor: Executor = executar_pedido,
        store: T.TaskStore | None = None,
        continuador: Continuador = continuar_pedido,
        pausas: T.PausaStore | None = None,
    ) -> None:
        self.executor = executor
        self.continuador = continuador
        self.store = store or T.TaskStore()
        self.pausas = pausas or T.PausaStore()  # task_id -> PausaMcp (requestState), por Task
        self.metodos = {"SendMessage": self.send_message, "GetTask": self.get_task}

    # --- metodos ------------------------------------------------------------------

    async def send_message(self, params: dict[str, Any], traceparent: str | None) -> dict[str, Any]:
        message = params.get("message")
        texto = _texto_da_mensagem(message)
        task_id = message.get("taskId")
        if task_id is not None:
            return await self._continuar(task_id, message, texto, traceparent)

        try:
            pedido = parse_pedido(texto)
        except PedidoInvalido as exc:
            raise RpcError(INVALID_PARAMS, str(exc), {"texto": texto}) from None

        ctx = message.get("contextId") if isinstance(message.get("contextId"), str) else None
        with self.store.lock:
            task = self.store.criar(message, ctx, traceparent)
            task.transitar(T.WORKING)
        desfecho = await run_in_threadpool(self._executar, pedido, traceparent)
        return self._aplicar(task, desfecho)

    async def _continuar(self, task_id: Any, message: dict[str, Any], texto: str, traceparent: str | None) -> dict[str, Any]:
        """Continuacao de uma Task pausada (`escolha=...`)."""
        task = self.store.obter(task_id) if isinstance(task_id, str) else None
        if task is None:
            raise RpcError(TASK_NOT_FOUND, f"Task nao encontrada: {task_id}")
        if task.terminal:
            raise RpcError(UNSUPPORTED_OPERATION, f"Task {task.id} ja esta em estado terminal ({task.estado})")
        if task.estado != T.INPUT_REQUIRED:
            raise RpcError(UNSUPPORTED_OPERATION, f"Task {task.id} nao aceita mensagens no estado {task.estado}")
        try:
            escolha = parse_escolha(texto)
        except PedidoInvalido as exc:
            raise RpcError(INVALID_PARAMS, str(exc), {"texto": texto}) from None

        with self.store.lock:
            # Reconfere sob o lock: duas continuacoes simultaneas nao passam as duas.
            if task.estado != T.INPUT_REQUIRED:
                raise RpcError(UNSUPPORTED_OPERATION, f"Task {task.id} nao aceita mensagens no estado {task.estado}")
            pausa = self.pausas.obter(task.id)
            if pausa is None:  # nao deveria acontecer: pausada sem estado guardado
                raise RpcError(INTERNAL_ERROR, "Task pausada sem estado guardado")
            if escolha != RECUSAR and escolha not in pausa.alternativas:
                # Validacao pelo proprio agente, contra as alternativas que ele ja tem: sem tocar no MCP.
                task.repetir_pausa(message, linha_alternativas(pausa.alternativas))
                return {"task": task.to_wire()}
            task.history.append(message)
            task.transitar(T.WORKING)
            self.pausas.retirar(task.id)
            if task.traceparent is None:
                task.traceparent = traceparent  # a Task herda o trace de quem a continua, se ainda nao tinha

        desfecho = await run_in_threadpool(self._continuar_mcp, pausa, escolha, task.traceparent)
        return self._aplicar(task, desfecho)

    def _aplicar(self, task: T.Task, desfecho: Desfecho) -> dict[str, Any]:
        with self.store.lock:
            if desfecho.pausa is not None:
                self.pausas.guardar(task.id, desfecho.pausa)
                task.transitar(T.INPUT_REQUIRED, desfecho.texto)
            elif desfecho.sucesso:
                task.adicionar_artifact("reserva", desfecho.artifact or "{}")
                task.transitar(T.COMPLETED, desfecho.texto)
            elif desfecho.cancelado:
                task.transitar(T.CANCELED, desfecho.texto)
            else:
                task.transitar(T.FAILED, desfecho.texto)
            return {"task": task.to_wire()}

    def _executar(self, pedido, traceparent):
        try:
            return self.executor(pedido, traceparent)
        except Exception as exc:  # o executor nunca deve derrubar a Task em silencio
            return Desfecho(False, f"Erro interno do agente: {type(exc).__name__}")

    def _continuar_mcp(self, pausa, escolha, traceparent):
        try:
            return self.continuador(pausa, escolha, traceparent)
        except Exception as exc:
            return Desfecho(False, f"Erro interno do agente: {type(exc).__name__}")

    async def get_task(self, params: dict[str, Any], traceparent: str | None) -> dict[str, Any]:
        task_id = params.get("id")
        if not isinstance(task_id, str):
            raise RpcError(INVALID_PARAMS, "params.id (string) e obrigatorio")
        with self.store.lock:
            task = self.store.obter(task_id)
            if task is None:
                raise RpcError(TASK_NOT_FOUND, f"Task nao encontrada: {task_id}")
            return {"task": task.to_wire()}

    # --- HTTP ---------------------------------------------------------------------

    async def card(self, request: Request) -> JSONResponse:
        return JSONResponse(agent_card())

    @staticmethod
    def _traceparent_valido(request: Request) -> str | None:
        tp = request.headers.get("traceparent")
        return tp if trace_id(tp) else None

    async def rpc(self, request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except ValueError:
            return self._erro(None, PARSE_ERROR, "JSON invalido")
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
            return self._erro(body.get("id") if isinstance(body, dict) else None, INVALID_REQUEST, "request JSON-RPC 2.0 invalido")
        req_id = body.get("id")
        handler = self.metodos.get(body["method"])
        if handler is None:
            return self._erro(req_id, METHOD_NOT_FOUND, f"Metodo nao suportado: {body['method']}")
        params = body.get("params") or {}
        if not isinstance(params, dict):
            return self._erro(req_id, INVALID_PARAMS, "params deve ser um objeto")
        try:
            result = await handler(params, self._traceparent_valido(request))
        except RpcError as e:
            return self._erro(req_id, e.code, e.message, e.data)
        return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result})

    @staticmethod
    def _erro(req_id: Any, code: int, message: str, data: Any = None) -> JSONResponse:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return JSONResponse({"jsonrpc": "2.0", "id": req_id, "error": err})

    def build(self) -> Starlette:
        return Starlette(
            routes=[
                Route("/.well-known/agent-card.json", self.card, methods=["GET"]),
                Route(config.A2A_PATH, self.rpc, methods=["POST"]),
            ]
        )


def build_app(
    executor: Executor = executar_pedido,
    store: T.TaskStore | None = None,
    continuador: Continuador = continuar_pedido,
    pausas: T.PausaStore | None = None,
) -> Starlette:
    return A2AApp(executor, store, continuador, pausas).build()
