"""Entrada: `python -m servidor_mcp`."""

import sys

import uvicorn

from . import config
from .request_state import ConfigError
from .server import build_app


def main() -> None:
    try:
        app = build_app()
    except ConfigError as exc:
        print(f"erro de configuracao: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1)
    print(
        f"servidor-mcp ouvindo em http://{config.HOST}:{config.PORT}{config.MCP_PATH}",
        file=sys.stderr,
        flush=True,
    )
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="info")


if __name__ == "__main__":
    main()
