"""Configuracao por variavel de ambiente, com os padroes do desafio."""

import os

MCP_URL = os.environ.get("AGENTE_MCP_URL", "http://localhost:7301/mcp")
PROTOCOL_VERSION = "2026-07-28"
POLITICA_URI = "politica://uso"

# --- servidor A2A (porta 7300, endpoint JSON-RPC em /a2a) ---
A2A_HOST = os.environ.get("A2A_HOST", "127.0.0.1")
A2A_PORT = int(os.environ.get("A2A_PORT", "7300"))
A2A_PATH = "/a2a"
# URL publica anunciada no Agent Card
A2A_PUBLIC_URL = os.environ.get("A2A_PUBLIC_URL", f"http://localhost:{A2A_PORT}{A2A_PATH}")
