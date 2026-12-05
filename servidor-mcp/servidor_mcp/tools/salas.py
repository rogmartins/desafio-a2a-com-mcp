"""Tool `listar_salas`."""

import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel

from servidor_mcp import config


class SalaOut(BaseModel):
    id: str
    nome: str
    capacidade: int
    recursos: list[str]


class ListaDeSalas(BaseModel):
    salas: list[SalaOut]


def carregar_salas(caminho: Path | None = None) -> ListaDeSalas:
    caminho = caminho or config.DADOS_DIR / "salas.json"
    with open(caminho, encoding="utf-8") as f:
        return ListaDeSalas(salas=json.load(f))


def register(mcp: MCPServer) -> None:
    # Retornando o modelo Pydantic, o SDK gera o outputSchema, devolve o
    # structuredContent e tambem o mesmo JSON serializado em um bloco de texto.
    @mcp.tool(
        name="listar_salas",
        description="Lista todas as salas com capacidade e recursos.",
        structured_output=True,
    )
    def listar_salas() -> ListaDeSalas:
        return carregar_salas()
