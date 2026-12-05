"""Os testes sobem o servidor MCP REAL como subprocess (nunca importam codigo dele).

Escolha: subprocess por teste, em porta livre e com estado limpo, em vez de exigir
um servidor ja rodando. Assim os testes sao hermeticos (reservas de um teste nao
vazam para outro) e rodam com um unico `pytest`. O Python do servidor vem de
`SERVIDOR_MCP_PYTHON` (padrao: servidor-mcp/.venv/bin/python do repositorio).
"""

import contextlib
import os
import re
import secrets
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

REPO = Path(__file__).resolve().parents[2]
SERVIDOR_DIR = REPO / "servidor-mcp"
SERVIDOR_PYTHON = Path(os.environ.get("SERVIDOR_MCP_PYTHON", SERVIDOR_DIR / ".venv" / "bin" / "python"))

LINHA_LOG = re.compile(r"^request method=(?P<method>\S+) id=(?P<id>\S+) traceparent=(?P<traceparent>\S+)$")


@dataclass
class Servidor:
    url: str
    log_path: Path
    _ignorar: int = 0  # requests da subida (probe), descartados

    def requests(self) -> list[dict]:
        """Requests que o servidor registrou no stderr, em ordem (metodo, id, traceparent)."""
        achados = []
        for linha in self.log_path.read_text().splitlines():
            if m := LINHA_LOG.match(linha):
                achados.append(m.groupdict())
        return achados[self._ignorar:]


def _porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def iniciar_servidor(tmp_path: Path, nome: str = "servidor"):
    if not SERVIDOR_PYTHON.exists():
        pytest.skip(f"Python do servidor MCP nao encontrado em {SERVIDOR_PYTHON} (defina SERVIDOR_MCP_PYTHON)")
    porta = _porta_livre()
    log_path = tmp_path / f"{nome}.log"
    env = {**os.environ, "MCP_PORT": str(porta), "REQUEST_STATE_SECRET": secrets.token_hex(32)}
    with open(log_path, "w") as log:
        proc = subprocess.Popen(
            [str(SERVIDOR_PYTHON), "-m", "servidor_mcp"], cwd=SERVIDOR_DIR, env=env,
            stdout=subprocess.DEVNULL, stderr=log,
        )
        url = f"http://127.0.0.1:{porta}/mcp"
        try:
            for _ in range(100):
                if proc.poll() is not None:
                    pytest.fail(f"servidor MCP morreu na subida:\n{log_path.read_text()}")
                try:
                    httpx.post(url, timeout=1)  # qualquer resposta HTTP = de pe
                    break
                except httpx.HTTPError:
                    time.sleep(0.1)
            else:
                pytest.fail("servidor MCP nao subiu a tempo")
            time.sleep(0.1)
            srv = Servidor(url, log_path)
            srv._ignorar = len(srv.requests())  # descarta o probe de readiness
            yield srv
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


@pytest.fixture
def servidor(tmp_path):
    with iniciar_servidor(tmp_path) as srv:
        yield srv


@pytest.fixture
def novo_servidor(tmp_path):
    """Fabrica de servidores limpos adicionais (para comparar execucoes independentes)."""
    contador = iter(range(100))

    @contextlib.contextmanager
    def _novo():
        with iniciar_servidor(tmp_path, f"extra{next(contador)}") as srv:
            yield srv

    return _novo


@pytest.fixture
def client(servidor):
    from agente.mcp_client import McpClient

    with McpClient(url=servidor.url) as c:
        yield c
