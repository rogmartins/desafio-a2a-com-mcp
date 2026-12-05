# A Ponte: um agente A2A com MCP por dentro

Central de Salas da Hill Valley Tech: um **servidor MCP** (`servidor-mcp/`, porta `7301`) expõe as salas, e um **agente** (`agente/`, porta `7300`) fala com ele por dentro como cliente MCP e se oferece por fora como servidor A2A. Quando o MCP responde `input_required` (sala ocupada), o agente pausa a Task A2A, devolve as alternativas ao cliente e, na continuação, repete o `tools/call` original com um id novo.

Python 3.10+ nos dois projetos, versões travadas nos `pyproject.toml`. `dados/`, `validador/` e `exemplos/` são do starter e não foram alterados.

## Como rodar

Pré-requisitos: `git`, `python3` (3.10 ou superior). Os comandos abaixo valem para Linux e macOS, a partir de um clone limpo.

**1. Clonar**

```bash
git clone https://github.com/rogmartins/desafio-a2a-com-mcp.git
cd desafio-a2a-com-mcp
```

**2. Gerar a chave do `requestState`** (obrigatória: o servidor MCP não sobe sem ela, e não existe valor padrão). Gere uma chave nova e exporte-a no terminal onde o servidor MCP vai rodar:

```bash
export REQUEST_STATE_SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))")
```

A chave precisa ter no mínimo 32 bytes (o comando acima gera 64 caracteres hexadecimais). Para que um `requestState` sobreviva a um restart do servidor MCP, o novo processo deve subir com a **mesma** chave.

**3. Terminal 1: servidor MCP** (porta `7301`, endpoint `http://localhost:7301/mcp`; o stderr mostra método, id e `traceparent` de cada request)

```bash
cd servidor-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m servidor_mcp
```

**4. Terminal 2: agente** (porta `7300`, endpoint A2A `http://localhost:7300/a2a`, card em `http://localhost:7300/.well-known/agent-card.json`)

```bash
cd agente
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/python -m agente servir
```

**5. Terminal 3: validador** (a partir da raiz do clone)

```bash
python3 validador/validar.py --agente http://localhost:7300 --mcp http://localhost:7301
```

O validador termina com código de saída `0` somente se as 36 verificações passarem. **Reinicie os dois processos antes de cada execução**: as reservas ficam em memória, e as criadas por uma execução mudam o resultado da seguinte.

**Opcionais**

- Variáveis de ambiente (os padrões são os do enunciado): `MCP_HOST`, `MCP_PORT` (`7301`), `DADOS_DIR` e `REQUEST_STATE_TTL_SECONDS` no servidor MCP; `A2A_HOST`, `A2A_PORT` (`7300`), `A2A_PUBLIC_URL` (URL anunciada no card) e `AGENTE_MCP_URL` (`http://localhost:7301/mcp`) no agente.
- Agente como cliente MCP puro, sem A2A (a escolha da sala alternativa pode vir em `--escolha <id-da-sala>` ou `--escolha recusar`; sem ela o agente pergunta):

  ```bash
  cd agente
  .venv/bin/python -m agente reservar --sala sala-garagem --inicio 2026-11-03T14:00:00-03:00 --fim 2026-11-03T15:00:00-03:00 --responsavel Marty --escolha sala-fusca
  ```

- Testes (`pytest`). Primeiro instale o servidor MCP, que os testes do agente sobem como subprocess (cada teste usa uma porta livre e um estado limpo):

  ```bash
  (cd servidor-mcp && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest -q)
  (cd agente && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest -q)
  ```

  O Python do servidor usado pelos testes do agente é `servidor-mcp/.venv/bin/python`; outro pode ser indicado com `SERVIDOR_MCP_PYTHON`.

## Onde a ponte acontece

A pausa nasce em `agente/agente/a2a/executor.py`, na função `executar_pedido`: ela chama o servidor MCP pelo cliente próprio (`agente/agente/mcp_client.py`, sem o SDK `mcp`, para que o `input_required` chegue cru), `agente/agente/reserva.py::tentar` lê o `input_required` (chave de `inputRequests`, `enum` das alternativas e `requestState`) e `executar_pedido` o devolve como um `Desfecho` com uma `PausaMcp`. Em `agente/agente/a2a/server.py`, o método `A2AApp._aplicar` guarda essa pausa em `self.pausas` (`PausaStore`, indexada pelo id da Task) e chama `task.transitar(T.INPUT_REQUIRED, "alternativas: ...")`: é ali que o `input_required` do MCP vira `TASK_STATE_INPUT_REQUIRED`. O caminho de volta é o `SendMessage` de continuação (`escolha=<id>`), tratado por `A2AApp._continuar` em `server.py`: a escolha é validada contra as alternativas guardadas (fora do `enum` a Task segue pausada, sem chamar o MCP), a pausa daquela Task é recuperada e `executor.continuar_pedido` chama `agente/agente/reserva.py::retomar`, que faz `McpClient.call_tool(..., inputResponses={<mesma chave>: {...}}, requestState=t.pausa.request_state)`. É nesse ponto que o `requestState` volta, ecoado sem modificação, ao servidor MCP, num `tools/call` com id de JSON-RPC novo (contador único do processo em `mcp_client.py`). O agente nunca abre o `requestState`, e ele não aparece em nenhuma resposta A2A: a pausa fica no `PausaStore`, fora do objeto Task que `GetTask` e `SendMessage` serializam.

## Decisões técnicas

- **Proteção do `requestState`.** HMAC-SHA256, com a biblioteca padrão do Python (`hmac` e `hashlib`): o codec `HmacRequestStateCodec` (`servidor-mcp/servidor_mcp/request_state.py`) é plugado em `RequestStateSecurity(codec=...)` do SDK oficial `mcp` 2.3.0. O token é `v1h.<payload>.<mac>`; o prefixo de versão entra no MAC, a comparação é em tempo constante e só a codificação base64url canônica é aceita, então trocar qualquer caractere dá `-32602`. O SDK sela dentro do payload, além do pedido original (sala, início, fim, responsável e alternativas, para o servidor não guardar nada entre o `input_required` e o retry), a expiração, o método, o nome da tool, um digest dos argumentos e o nome do serviço. Por isso um retry com argumentos diferentes dos originais é **rejeitado** com `-32602`, e um retry funciona mesmo depois de reiniciar o servidor MCP, desde que a chave seja a mesma. O conteúdo é assinado, não cifrado (legível, mas inalterável). A chave vem só de `REQUEST_STATE_SECRET` (mínimo de 32 bytes, sem valor padrão no código); sem ela o processo encerra com código 1 e uma mensagem que diz como gerá-la.
- **Validade.** 10 minutos (600 s) por padrão, dentro da faixa exigida de 5 a 30 minutos. É configurável por `REQUEST_STATE_TTL_SECONDS`; valores fora de 300 a 1800 impedem o servidor de subir. Depois disso o retry recebe `-32602`.
- **Onde ficam as Tasks.** Em memória, por processo: o `TaskStore` e o `PausaStore` (`agente/agente/a2a/tasks.py`) vivem no processo do agente, e as reservas no `ReservaRepo` (`servidor-mcp/servidor_mcp/estado.py`) vivem no processo do servidor MCP. Nada é gravado em disco, e reiniciar o agente perde as Tasks. O estado de cada pausa é indexado pelo id da Task, nunca em variável global compartilhada, então duas Tasks pausadas ao mesmo tempo não trocam de `requestState`.
- **Agente.** Cliente MCP próprio sobre `httpx`, sem callback de elicitation do SDK e sem LLM no caminho de execução; a regra de negócio (conflito, política, alternativas) é do servidor MCP, e o agente só traduz protocolo. O `traceparent` recebido no `SendMessage` é guardado na Task e propagado, com o mesmo trace-id e um span-id novo, em todos os requests MCP dela, inclusive o retry da continuação.
- **Limitação do SDK, com evidência.** O `mcp` 2.3.0 escolhe o caminho de atendimento pelo header `MCP-Protocol-Version`. Um request sem esse header cai no transporte *legacy* (com sessão) e recebe `-32600`, não `-32602`:

  ```
  $ curl -s -X POST http://localhost:7301/mcp -H "Content-Type: application/json" \
      -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
  {"jsonrpc":"2.0","id":null,"error":{"code":-32600,"message":"Bad Request: Missing session ID"}}
  ```

  Com `MCP-Protocol-Version: 2026-07-28` (e `Accept` e `Mcp-Method`), `_meta` ausente ou incompleto dá `-32602` com HTTP 400. O validador sempre envia esses headers. Em `resources/read`, o `Mcp-Name` precisa ser a URI do recurso.

## Saída do validador

Saída completa e real da última execução (clone limpo, seguindo apenas este README, com os dois processos recém-iniciados; código de saída `0`):

```text
trace-id desta execucao: 4288844d21399695facb2fbf83e89b98
procure esse valor no stderr do servidor MCP para conferir a propagacao do traceparent.

PASS 01 tools/list traz as tres tools
PASS 02 toda tool tem inputSchema de objeto
PASS 03 listar_salas devolve structuredContent e o mesmo JSON em texto
PASS 04 _meta sem protocolVersion devolve -32602 e HTTP 400
PASS 05 _meta sem clientCapabilities devolve -32602 e HTTP 400
PASS 06 tool inexistente e recusada, por -32602 ou por isError
PASS 07 resources/read de politica://uso devolve a politica
PASS 08 resources/read de URI inexistente devolve -32602
PASS 09 sala inexistente devolve isError com a mensagem exata
PASS 10 fora da janela devolve isError com a mensagem exata
PASS 11 duracao acima de 2h devolve isError com a mensagem exata
PASS 12 intervalo invertido devolve isError com a mensagem exata
PASS 13 conflito devolve input_required com inputRequests e requestState
PASS 14 a elicitation e form mode e oferece as alternativas na ordem certa
PASS 15 conflito sem a capability elicitation devolve -32021 e HTTP 400
PASS 16 retry com inputResponses e requestState conclui a reserva
PASS 17 requestState adulterado e rejeitado com -32602
PASS 18 argumentos adulterados no retry nao tomam efeito
PASS 19 recusa conclui sem reservar e sem isError
PASS 20 conflito sem alternativa possivel devolve isError com a mensagem exata

PASS 21 agent card responde 200 no well-known com JSON
PASS 22 o card declara a interface JSON-RPC com url e versao 1.0
PASS 23 o card declara a skill reservar-sala
PASS 24 SendMessage com sala livre conclui a Task
PASS 25 o artifact chama reserva e traz a versao da politica
PASS 26 GetTask devolve id, contextId e estado corrente
PASS 27 SendMessage com sala ocupada pausa a Task
PASS 28 a Task pausada lista as alternativas na ordem certa
PASS 29 escolha fora do enum mantem a Task pausada
PASS 30 a continuacao conclui a Task na sala escolhida
PASS 31 SendMessage em Task terminal e recusado
PASS 32 a recusa termina a Task em CANCELED
PASS 33 duas Tasks pausadas ao mesmo tempo concluem cada uma com a sua reserva
PASS 34 nenhuma resposta A2A carrega o requestState
PASS 35 sala inexistente termina a Task em FAILED com a mensagem da tool
PASS 36 o agente e deterministico: o mesmo pedido produz a mesma pausa

resumo: 36 passaram, 0 falharam, de 36 verificacoes
```
