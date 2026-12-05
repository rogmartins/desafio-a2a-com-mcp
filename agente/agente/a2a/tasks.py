"""Task A2A: estados, transicoes e armazenamento em memoria."""

import secrets
import threading
from dataclasses import dataclass, field
from typing import Any

SUBMITTED = "TASK_STATE_SUBMITTED"
WORKING = "TASK_STATE_WORKING"
INPUT_REQUIRED = "TASK_STATE_INPUT_REQUIRED"  # usado a partir da Etapa 7
COMPLETED = "TASK_STATE_COMPLETED"
FAILED = "TASK_STATE_FAILED"
CANCELED = "TASK_STATE_CANCELED"

TERMINAIS = frozenset({COMPLETED, FAILED, CANCELED})
TRANSICOES = {
    SUBMITTED: {WORKING},
    WORKING: {COMPLETED, FAILED, CANCELED, INPUT_REQUIRED},
    INPUT_REQUIRED: {WORKING, CANCELED, FAILED},
    COMPLETED: set(),
    FAILED: set(),
    CANCELED: set(),
}


class TransicaoInvalida(Exception):
    pass


def novo_id(prefixo: str) -> str:
    return f"{prefixo}-{secrets.token_hex(6)}"


@dataclass
class Task:
    id: str
    context_id: str
    estado: str = SUBMITTED
    mensagem_status: dict[str, Any] | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    transicoes: list[str] = field(default_factory=lambda: [SUBMITTED])  # trilha, para inspecao
    traceparent: str | None = None  # do cliente A2A; nunca vai para o JSON da Task

    @property
    def terminal(self) -> bool:
        return self.estado in TERMINAIS

    def mensagem_agente(self, texto: str) -> dict[str, Any]:
        return {
            "messageId": novo_id("msg"),
            "role": "ROLE_AGENT",
            "parts": [{"text": texto}],
            "taskId": self.id,
            "contextId": self.context_id,
        }

    def transitar(self, novo: str, texto: str | None = None) -> None:
        """Muda de estado (so por transicao permitida); `texto` vira a mensagem de status e entra no historico."""
        if novo not in TRANSICOES[self.estado]:
            raise TransicaoInvalida(f"{self.estado} -> {novo}")
        self.estado = novo
        self.transicoes.append(novo)
        if texto is not None:
            self.mensagem_status = self.mensagem_agente(texto)
            self.history.append(self.mensagem_status)

    def repetir_pausa(self, mensagem_usuario: dict[str, Any], texto: str) -> None:
        """Escolha invalida: a Task segue em INPUT_REQUIRED e a mesma linha de alternativas e repetida."""
        if self.estado != INPUT_REQUIRED:
            raise TransicaoInvalida(f"{self.estado} nao esta pausada")
        self.history.append(mensagem_usuario)
        self.mensagem_status = self.mensagem_agente(texto)
        self.history.append(self.mensagem_status)

    def adicionar_artifact(self, nome: str, texto: str) -> None:
        self.artifacts.append({"artifactId": novo_id("art"), "name": nome, "parts": [{"text": texto}]})

    def to_wire(self) -> dict[str, Any]:
        status: dict[str, Any] = {"state": self.estado}
        if self.mensagem_status is not None:
            status["message"] = self.mensagem_status
        return {
            "id": self.id,
            "contextId": self.context_id,
            "status": status,
            "history": list(self.history),
            "artifacts": list(self.artifacts),
        }


class PausaStore:
    """`task_id -> PausaMcp`: o requestState de cada Task, isolado por chave de Task.

    Fica FORA do objeto Task (e portanto fora de qualquer resposta A2A).
    """

    def __init__(self) -> None:
        self._pausas: dict[str, Any] = {}
        self._lock = threading.Lock()

    def guardar(self, task_id: str, pausa: Any) -> None:
        with self._lock:
            self._pausas[task_id] = pausa

    def retirar(self, task_id: str) -> Any | None:
        with self._lock:
            return self._pausas.pop(task_id, None)

    def obter(self, task_id: str) -> Any | None:
        with self._lock:
            return self._pausas.get(task_id)


class TaskStore:
    """Tasks em memoria (nao sobrevivem a restart). Um lock protege criacao e leitura."""

    def __init__(self) -> None:
        self._tasks: dict[str, Task] = {}
        self.lock = threading.RLock()

    def criar(self, mensagem_usuario: dict[str, Any], context_id: str | None = None, traceparent: str | None = None) -> Task:
        with self.lock:
            task = Task(id=novo_id("task"), context_id=context_id or novo_id("ctx"), traceparent=traceparent)
            task.history.append(mensagem_usuario)
            self._tasks[task.id] = task
            return task

    def obter(self, task_id: str) -> Task | None:
        with self.lock:
            return self._tasks.get(task_id)
