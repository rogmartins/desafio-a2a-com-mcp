"""Protecao do `requestState` do MRTR: assinatura HMAC-SHA256 (sem cifra) e expiracao.

O SDK (RequestStateBoundary) ja sela toda saida e verifica toda entrada; aqui
so se fornece o codec e a politica:

- integridade: HMAC-SHA256 com a chave de REQUEST_STATE_SECRET. O conteudo fica
  legivel para o cliente, mas qualquer alteracao de um caractere e rejeitada
  (-32602 "Invalid or expired requestState");
- expiracao: `exp` no envelope, TTL configuravel (5 a 30 min);
- vinculo com o request: o SDK sela no envelope um digest de nome+argumentos do
  `tools/call` original. Se o retry mandar argumentos diferentes, o estado e
  rejeitado (-32602) — e a abordagem de "rejeitar" para argumentos divergentes.
- sem estado no servidor: tudo vai no token, entao ele sobrevive a restart
  desde que a mesma chave seja usada.
"""

import base64
import hashlib
import hmac
import os

from mcp.server.request_state import InvalidRequestState, RequestStateSecurity

ENV_SECRET = "REQUEST_STATE_SECRET"
ENV_TTL = "REQUEST_STATE_TTL_SECONDS"
MIN_SECRET_LEN = 32
TTL_MIN, TTL_MAX, TTL_DEFAULT = 5 * 60, 30 * 60, 10 * 60

_PREFIX = "v1h."  # versao + algoritmo; entra no MAC, entao nao pode ser trocado


class ConfigError(RuntimeError):
    """Configuracao invalida do requestState; a mensagem diz como corrigir."""


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64u_decode(text: str) -> bytes:
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if _b64u(raw) != text:  # so a forma canonica: nenhum caractere "sobra"
        raise ValueError("base64url nao canonico")
    return raw


class HmacRequestStateCodec:
    """Token `v1h.<payload b64url>.<mac b64url>`; MAC = HMAC-SHA256(secret, prefixo + payload)."""

    def __init__(self, secret: bytes) -> None:
        if len(secret) < MIN_SECRET_LEN:
            raise ValueError(f"a chave deve ter ao menos {MIN_SECRET_LEN} bytes")
        self._secret = bytes(secret)

    def _mac(self, signed: str) -> bytes:
        return hmac.new(self._secret, signed.encode("ascii"), hashlib.sha256).digest()

    def seal(self, payload: bytes) -> str:
        signed = _PREFIX + _b64u(payload)
        return f"{signed}.{_b64u(self._mac(signed))}"

    def unseal(self, token: str) -> bytes:
        try:
            if not token.startswith(_PREFIX):
                raise InvalidRequestState("malformed")
            signed, _, mac_b64 = token.rpartition(".")
            if not signed.startswith(_PREFIX) or signed == _PREFIX.rstrip("."):
                raise InvalidRequestState("malformed")
            mac = _b64u_decode(mac_b64)
            payload = _b64u_decode(signed[len(_PREFIX):])
        except (ValueError, UnicodeError) as exc:
            raise InvalidRequestState("malformed") from exc
        if not hmac.compare_digest(mac, self._mac(signed)):
            raise InvalidRequestState("seal")
        return payload


def carregar_segredo(environ=os.environ) -> bytes:
    segredo = environ.get(ENV_SECRET, "")
    if not segredo:
        raise ConfigError(
            f"{ENV_SECRET} nao definida. O requestState e assinado com essa chave e nao ha valor padrao.\n"
            "Gere uma e exporte antes de subir o servidor:\n"
            f"  export {ENV_SECRET}=$(python3 -c \"import secrets; print(secrets.token_hex(32))\")"
        )
    if len(segredo.encode()) < MIN_SECRET_LEN:
        raise ConfigError(
            f"{ENV_SECRET} muito curta ({len(segredo.encode())} bytes); use pelo menos {MIN_SECRET_LEN}.\n"
            "Gere uma com: python3 -c \"import secrets; print(secrets.token_hex(32))\""
        )
    return segredo.encode()


def carregar_ttl(environ=os.environ) -> float:
    bruto = environ.get(ENV_TTL)
    if bruto is None or bruto == "":
        return float(TTL_DEFAULT)
    try:
        ttl = float(bruto)
    except ValueError:
        raise ConfigError(f"{ENV_TTL} invalida: {bruto!r} (esperado numero de segundos)") from None
    if not (TTL_MIN <= ttl <= TTL_MAX):
        raise ConfigError(f"{ENV_TTL}={ttl:g} fora da faixa permitida: {TTL_MIN} a {TTL_MAX} segundos (5 a 30 min)")
    return ttl


def criar_seguranca(environ=os.environ) -> RequestStateSecurity:
    return RequestStateSecurity(
        codec=HmacRequestStateCodec(carregar_segredo(environ)),
        ttl=carregar_ttl(environ),
    )
