"""Entrada: `python -m servidor_mcp`."""

import sys

import uvicorn

from . import config
from .server import build_app


def main() -> None:
    print(
        f"servidor-mcp ouvindo em http://{config.HOST}:{config.PORT}{config.MCP_PATH}",
        file=sys.stderr,
        flush=True,
    )
    uvicorn.run(build_app(), host=config.HOST, port=config.PORT, log_level="info")


if __name__ == "__main__":
    main()
