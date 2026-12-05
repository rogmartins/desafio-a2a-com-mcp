"""Configuracao via variaveis de ambiente, com os padroes exigidos pelo desafio."""

import os
from pathlib import Path

HOST = os.environ.get("MCP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_PORT", "7301"))
MCP_PATH = "/mcp"

# servidor-mcp/servidor_mcp/config.py -> raiz do repositorio = parents[2]
REPO_ROOT = Path(__file__).resolve().parents[2]
DADOS_DIR = Path(os.environ.get("DADOS_DIR", REPO_ROOT / "dados"))
