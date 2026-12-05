"""Parsing deterministico do formato fixo do pedido (nao e linguagem natural).

    reservar sala=<id> inicio=<iso8601> fim=<iso8601> responsavel=<nome>
"""

import re
from dataclasses import dataclass

FORMATO = "reservar sala=<id> inicio=<iso8601> fim=<iso8601> responsavel=<nome>"

_PEDIDO = re.compile(
    r"^reservar sala=(?P<sala>\S+) inicio=(?P<inicio>\S+) fim=(?P<fim>\S+) responsavel=(?P<responsavel>\S(?:.*\S)?)$"
)


class PedidoInvalido(ValueError):
    """Texto fora do formato fixo."""


@dataclass(frozen=True)
class Pedido:
    sala: str
    inicio: str
    fim: str
    responsavel: str

    def como_valores(self) -> dict[str, str]:
        return {"sala": self.sala, "inicio": self.inicio, "fim": self.fim, "responsavel": self.responsavel}


def parse_pedido(texto: str) -> Pedido:
    m = _PEDIDO.match(texto.strip()) if isinstance(texto, str) else None
    if m is None:
        raise PedidoInvalido(f"Pedido fora do formato esperado. Use: {FORMATO}")
    return Pedido(**m.groupdict())


# --- continuacao de uma Task pausada: `escolha=<id-da-sala>` ou `escolha=recusar` ---

RECUSAR = "recusar"
FORMATO_ESCOLHA = "escolha=<id-da-sala> (ou escolha=recusar)"
_ESCOLHA = re.compile(r"^escolha=(?P<valor>\S+)$")


def parse_escolha(texto: str) -> str:
    m = _ESCOLHA.match(texto.strip()) if isinstance(texto, str) else None
    if m is None:
        raise PedidoInvalido(f"Resposta fora do formato esperado. Use: {FORMATO_ESCOLHA}")
    return m.group("valor")
