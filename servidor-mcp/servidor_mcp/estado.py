"""Estado compartilhado entre as tools: salas (dados/salas.json) e reservas.

As reservas iniciais vem de dados/reservas.json; as criadas em runtime ficam
so em memoria (a Etapa 3, `reservar_sala`, grava via `ReservaRepo.adicionar`).
"""

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel

from . import config


class SalaOut(BaseModel):
    id: str
    nome: str
    capacidade: int
    recursos: list[str]


class Reserva(BaseModel):
    id: str
    sala: str
    inicio: str
    fim: str
    responsavel: str


def _ler_json(caminho: Path):
    with open(caminho, encoding="utf-8") as f:
        return json.load(f)


class ReservaRepo:
    def __init__(self, iniciais: list[Reserva] | None = None) -> None:
        self._reservas: list[Reserva] = list(iniciais or [])
        self._lock = threading.Lock()

    def da_sala(self, sala_id: str) -> list[Reserva]:
        with self._lock:
            return [r for r in self._reservas if r.sala == sala_id]

    def adicionar(self, reserva: Reserva) -> None:
        with self._lock:
            self._reservas.append(reserva)


@dataclass
class Estado:
    salas: list[SalaOut]
    reservas: ReservaRepo = field(default_factory=ReservaRepo)

    def sala(self, sala_id: str) -> SalaOut | None:
        return next((s for s in self.salas if s.id == sala_id), None)

    @classmethod
    def carregar(cls, dados_dir: Path | None = None) -> "Estado":
        dados = dados_dir or config.DADOS_DIR
        salas = [SalaOut(**s) for s in _ler_json(dados / "salas.json")]
        reservas = [Reserva(**r) for r in _ler_json(dados / "reservas.json")]
        return cls(salas=salas, reservas=ReservaRepo(reservas))
