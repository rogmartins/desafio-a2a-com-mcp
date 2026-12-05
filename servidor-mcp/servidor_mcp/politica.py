"""Regras de negocio compartilhadas por `consultar_disponibilidade` e `reservar_sala`."""

from datetime import datetime, time, timedelta, timezone

from mcp.server.mcpserver.exceptions import ToolError

from .estado import Estado, SalaOut

FUSO = timezone(timedelta(hours=-3))  # Sao Paulo
JANELA_INICIO = time(8, 0)
JANELA_FIM = time(20, 0)
DURACAO_MAXIMA = timedelta(hours=2)

ERRO_JANELA = "Fora da janela de uso: a politica permite reservas entre 08:00 e 20:00"
ERRO_DURACAO = "Duracao acima do limite: a politica permite no maximo 2 horas"
ERRO_INTERVALO = "Intervalo invalido: fim deve ser posterior a inicio"


def erro_sala(sala_id: str) -> str:
    return f"Sala inexistente: {sala_id}"


def _parse(valor: str) -> datetime:
    try:
        dt = datetime.fromisoformat(valor)
    except (ValueError, TypeError):
        raise ToolError(f"Data invalida: use ISO 8601, ex.: 2026-11-03T09:00:00-03:00 (recebido: {valor!r})")
    # Sem offset, assume o horario de Sao Paulo.
    return dt.replace(tzinfo=FUSO) if dt.tzinfo is None else dt


def _na_janela(dt: datetime) -> bool:
    return JANELA_INICIO <= dt.astimezone(FUSO).time() <= JANELA_FIM


def validar(estado: Estado, sala_id: str, inicio: str, fim: str) -> tuple[SalaOut, datetime, datetime]:
    """Aplica as validacoes na ordem do enunciado e levanta o primeiro erro.

    Ordem: sala -> janela -> duracao -> intervalo invertido/vazio.
    """
    sala = estado.sala(sala_id)
    if sala is None:
        raise ToolError(erro_sala(sala_id))
    ini, f = _parse(inicio), _parse(fim)
    if not (_na_janela(ini) and _na_janela(f)):
        raise ToolError(ERRO_JANELA)
    if f - ini > DURACAO_MAXIMA:
        raise ToolError(ERRO_DURACAO)
    if f <= ini:
        raise ToolError(ERRO_INTERVALO)
    return sala, ini, f


def conflitos(estado: Estado, sala_id: str, ini: datetime, fim: datetime):
    """Reservas da sala que se sobrepoem a [ini, fim) (intervalos encostados nao conflitam)."""
    return [
        r
        for r in estado.reservas.da_sala(sala_id)
        if _parse(r.inicio) < fim and ini < _parse(r.fim)
    ]


MAX_ALTERNATIVAS = 3


def alternativas(estado: Estado, sala: SalaOut, ini: datetime, fim: datetime) -> list[str]:
    """Ids das salas livres no intervalo com capacidade >= a da sala pedida.

    Ordem: capacidade crescente, empate por id; no maximo MAX_ALTERNATIVAS.
    """
    candidatas = [
        s
        for s in estado.salas
        if s.id != sala.id and s.capacidade >= sala.capacidade and not conflitos(estado, s.id, ini, fim)
    ]
    candidatas.sort(key=lambda s: (s.capacidade, s.id))
    return [s.id for s in candidatas[:MAX_ALTERNATIVAS]]
