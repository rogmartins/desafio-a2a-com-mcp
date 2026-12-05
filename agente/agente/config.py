"""Configuracao por variavel de ambiente, com os padroes do desafio."""

import os

MCP_URL = os.environ.get("AGENTE_MCP_URL", "http://localhost:7301/mcp")
PROTOCOL_VERSION = "2026-07-28"
POLITICA_URI = "politica://uso"
