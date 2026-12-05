"""Leitura do resource `politica://uso` e extracao da versao."""

from . import config
from .mcp_client import McpClient


class PoliticaInvalida(Exception):
    pass


def extrair_versao(texto: str) -> str:
    """`versao: 2026-11-01` na primeira linha -> `2026-11-01`."""
    primeira = texto.splitlines()[0] if texto else ""
    chave, _, valor = primeira.partition(":")
    if chave.strip() != "versao" or not valor.strip():
        raise PoliticaInvalida(f"primeira linha da politica sem 'versao: ...': {primeira!r}")
    return valor.strip()


def ler_versao(client: McpClient) -> str:
    contents = client.read_resource(config.POLITICA_URI)
    if not contents or "text" not in contents[0]:
        raise PoliticaInvalida("resource da politica sem conteudo textual")
    return extrair_versao(contents[0]["text"])
