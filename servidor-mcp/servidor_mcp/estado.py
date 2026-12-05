"""Estado compartilhado entre as tools: salas (dados/salas.json) e reservas.

As reservas iniciais vem de dados/reservas.json; as criadas em runtime ficam
so em memoria (a Etapa 3, `reservar_sala`, grava via `ReservaRepo.adicionar`).
"""

import json
import re
import threading
from contextlib import contextmanager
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


def _texto_politica(dados: Path) -> str:
    """Conteudo exato de politica-de-uso.md (bytes -> UTF-8, sem normalizar quebras de linha)."""
    return (dados / "politica-de-uso.md").read_bytes().decode("utf-8")


def _versao_politica(dados: Path) -> str:
    """Versao declarada na primeira linha de politica-de-uso.md (`versao: AAAA-MM-DD`)."""
    with open(dados / "politica-de-uso.md", encoding="utf-8") as f:
        primeira = f.readline().strip()
    chave, _, valor = primeira.partition(":")
    if chave.strip() != "versao" or not valor.strip():
        raise ValueError(f"politica-de-uso.md: primeira linha inesperada: {primeira!r}")
    return valor.strip()


class ReservaRepo:
    def __init__(self, iniciais: list[Reserva] | None = None) -> None:
        self._reservas: list[Reserva] = list(iniciais or [])
        # RLock: `transacao()` mantem o lock enquanto a tool consulta e grava.
        self._lock = threading.RLock()

    def da_sala(self, sala_id: str) -> list[Reserva]:
        with self._lock:
            return [r for r in self._reservas if r.sala == sala_id]

    def adicionar(self, reserva: Reserva) -> None:
        with self._lock:
            self._reservas.append(reserva)

    @contextmanager
    def transacao(self):
        """Segura o lock: checar conflito e gravar viram um passo atomico."""
        with self._lock:
            yield self

    def proximo_id(self) -> str:
        """`res-NNNN` seguinte ao maior id existente (as de reservas.json inclusive)."""
        with self._lock:
            numeros = [int(m.group(1)) for r in self._reservas if (m := re.fullmatch(r"res-(\d+)", r.id))]
            return f"res-{max(numeros, default=0) + 1:04d}"


@dataclass
class Estado:
    salas: list[SalaOut]
    reservas: ReservaRepo = field(default_factory=ReservaRepo)
    politica_versao: str = ""
    politica_texto: str = ""

    def sala(self, sala_id: str) -> SalaOut | None:
        return next((s for s in self.salas if s.id == sala_id), None)

    @classmethod
    def carregar(cls, dados_dir: Path | None = None) -> "Estado":
        dados = dados_dir or config.DADOS_DIR
        salas = [SalaOut(**s) for s in _ler_json(dados / "salas.json")]
        reservas = [Reserva(**r) for r in _ler_json(dados / "reservas.json")]
        return cls(
            salas=salas,
            reservas=ReservaRepo(reservas),
            politica_versao=_versao_politica(dados),
            politica_texto=_texto_politica(dados),
        )
