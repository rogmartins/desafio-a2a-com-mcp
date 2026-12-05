"""Log de cada request MCP no stderr (metodo, id e traceparent do `_meta`).

Middleware ASGI puro, fora do SDK, para registrar tambem os requests que o
transporte rejeita antes de chegar ao handler (ex.: `_meta` incompleto).
Nao usa o logging MCP depreciado (notifications/message) nem o stdout.
"""

import json
import sys

from starlette.types import ASGIApp, Receive, Scope, Send

TRACEPARENT_KEY = "traceparent"


def _linha(corpo: bytes) -> str:
    try:
        msg = json.loads(corpo)
    except ValueError:
        return "request method=<corpo-invalido> id=- traceparent=-"
    if not isinstance(msg, dict):
        return "request method=<corpo-invalido> id=- traceparent=-"
    params = msg.get("params")
    meta = params.get("_meta") if isinstance(params, dict) else None
    traceparent = meta.get(TRACEPARENT_KEY) if isinstance(meta, dict) else None
    return (
        f"request method={msg.get('method', '-')} "
        f"id={json.dumps(msg.get('id', '-'))} "
        f"traceparent={traceparent or '-'}"
    )


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp, stream=None) -> None:
        self.app = app
        self._stream = stream

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return

        # Le o corpo inteiro, registra e o reapresenta ao app.
        partes: list[bytes] = []
        mensagens = []
        while True:
            message = await receive()
            mensagens.append(message)
            if message["type"] != "http.request":
                break
            partes.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        print(_linha(b"".join(partes)), file=self._stream or sys.stderr, flush=True)

        pendentes = iter(mensagens)

        async def replay() -> dict:
            try:
                return next(pendentes)
            except StopIteration:
                return await receive()

        await self.app(scope, replay, send)
