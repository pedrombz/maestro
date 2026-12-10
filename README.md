# Maestro

[![CI](https://github.com/pedrombz/maestro/actions/workflows/ci.yml/badge.svg)](https://github.com/pedrombz/maestro/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![Streamlit 1.68+](https://img.shields.io/badge/Streamlit-1.68%2B-FF4B4B?logo=streamlit&logoColor=white)
![SQLite WAL](https://img.shields.io/badge/Persist%C3%AAncia-SQLite%20WAL-003B57?logo=sqlite&logoColor=white)
[![License: MIT](https://img.shields.io/badge/License-MIT-22C55E.svg)](LICENSE)
[![Security Policy](https://img.shields.io/badge/Security-SECURITY.md-0EA5E9.svg)](SECURITY.md)

Orquestrador leve de pipelines ETL em Python com painel de observabilidade em Streamlit (identidade visual Jangadeiro) e persistência em SQLite (modo WAL), projetado para rodar sem Docker e sem infraestrutura externa.

---

## Principais recursos

- **Agendamentos flexíveis:** suporta gatilhos por intervalo, expressão `cron`, horários fixos diários, monitoramento de pasta (`inbox`), encadeamento (`after`) e disparo manual.
- **Hot-reload de configurações:** alterações em `pipelines/*/config.yaml` são sincronizadas automaticamente pelo motor em até 15 segundos, sem necessidade de reinício.
- **Execução isolada e segura:** cada pipeline roda em subprocesso dedicado (`core.worker`) com trava por pipeline (evita execuções paralelas duplicadas), *timeout* configurável e retentativas automáticas.
- **Painel em tempo real:** atualização automática de métricas das últimas 24h, histórico visual por pipeline, filtro de execuções, visualização/download de logs e envio de arquivos direto pela interface.
- **Alertas integrados:** notificações automáticas em caso de falha ou tempo esgotado via Webhook (Microsoft Teams / Slack) e e-mail (SMTP + STARTTLS).

---

## Pré-requisitos e como rodar

- **Python 3.11 ou superior**

### 1. Configuração inicial (opcional)

Copie `.env.example` para `.env` e ajuste apenas o que precisar (banco de destino, pasta compartilhada `INBOX_DIR`, alertas por e-mail/webhook):

**Windows (CMD / PowerShell):**

```bat
copy .env.example .env
```

**Linux / macOS:**

```bash
cp .env.example .env
```

### 2. Execução automática (recomendado)

**Windows:**

```bat
run.bat
```

**Linux / macOS:**

```bash
chmod +x run.sh
./run.sh
```

Os scripts criam `.venv`, instalam as dependências de `requirements.txt`, iniciam `engine.py` em segundo plano e abrem o painel Streamlit (`app.py`).

### 3. Execução manual (dois terminais)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux:   source .venv/bin/activate
pip install -r requirements.txt

# Terminal 1 — motor de execução e agendamentos
python engine.py

# Terminal 2 — painel web
streamlit run app.py
```

---

## Arquitetura

O sistema é dividido em **dois processos independentes** que se comunicam exclusivamente pelo banco SQLite (`data/maestro.db` em modo `WAL`):

1. **`engine.py`**: mantém o scheduler (`APScheduler BackgroundScheduler`) com sincronização automática de `config.yaml` a cada 15 segundos, o monitor de pastas (`INBOX_DIR`), o `ThreadPoolExecutor` com trava por pipeline e o executor isolado por subprocesso (`core/worker.py`).
2. **`app.py`**: painel multipágina em Streamlit somente de leitura/comando (`Visão geral`, `Pipelines`, `Execuções e logs`). Ações manuais (**Executar agora**, **Reexecutar** e envio de arquivos) inserem registros na tabela `commands`, consumidos pelo `engine.py` a cada 2 segundos.

```mermaid
flowchart LR
    UI["Painel Streamlit (app.py)"] <-->|"Leitura de status/runs e fila de commands"| DB[("SQLite WAL (data/maestro.db)")]
    ENG["Motor (engine.py)"] <-->|"Agenda, heartbeat e commands"| DB
    INBOX["Pasta monitorada (INBOX_DIR)"] -->|"Novos arquivos"| ENG
    ENG -->|"Subprocesso isolado"| WRK["Worker (core.worker)"]
    WRK -->|"run(ctx)"| PIPE["pipelines/*/pipeline.py"]
    WRK -->|"Logs"| LOGS["data/logs/run_*.log"]
    ENG -->|"Falha ou timeout"| ALT["Webhook / E-mail SMTP"]
```

### Estrutura de diretórios

```text
maestro/
  .github/workflows/ci.yml  # Pipeline de CI (GitHub Actions)
  .streamlit/config.toml    # Tema claro/escuro e configurações visuais
  app.py                    # Entrada do painel Streamlit (navegação multipágina)
  app_pages/                # Páginas do painel (Visão geral, Pipelines, Execuções e logs)
  ui/                       # Formatadores em português, badges, gráficos e visualizador de logs
  assets/                   # Logo e ícone da marca
  engine.py                 # Scheduler, hot-reload de agendas, monitor de pastas e heartbeat
  config.py                 # Variáveis de ambiente e diretórios em data/
  core/
    db.py                   # Persistência SQLite (WAL)
    registry.py             # Descoberta e validação segura de pipelines em pipelines/*/
    context.py              # Classe Context passada para run(ctx)
    worker.py               # Subprocesso isolado: python -m core.worker
    runner.py               # Timeout, retentativas, captura de logs e alertas
    alerts.py               # Notificações via Webhook (Teams/Slack) e SMTP
  pipelines/                # Um diretório por ETL (config.yaml + pipeline.py)
  samples/                  # Arquivos de exemplo (ex: vendas_exemplo.csv)
  tests/                    # Suíte de testes unitários e de UI (unittest / pytest)
  pyproject.toml            # Metadados do projeto e configuração de pytest, ruff e mypy
  requirements.txt          # Dependências de execução
  .editorconfig             # Padronização de encoding e indentação
  data/                     # Criada automaticamente (banco, logs, output, processed, failed, inbox)
```

---

## Pipelines de exemplo inclusos

O repositório já vem com três pipelines prontos para testar o funcionamento imediatamente:

- **`exemplo_intervalo`**: executa automaticamente a cada 1 minuto simulando processamento e registrando logs em tempo real.
- **`exemplo_vendas`**: monitora a pasta `data/inbox/exemplo_vendas/` (ou aceita envio pelo botão **Enviar arquivo** no painel) para validar, limpar nulos, deduplicar por `id` e salvar o CSV tratado. Você pode testá-lo enviando o arquivo `samples/vendas_exemplo.csv`.
- **`classificador_retrancas`**: agente IA multiestágio (Google Gemini API) que agrupa retrancas consecutivas de telejornais em blocos, classifica por tema, subcategoria e `pauta_id`, faz 2ª passada automática em itens com confiança < 0,7 e gera saídas prontas em Excel (`.xlsx`, 3 abas) e CSV (`.csv`). Também pode ser usado interativamente pela página **Classificador** no painel Streamlit (com revisão/edição antes do download). Você pode testá-lo com `samples/retrancas_exemplo.csv`.

---

## Como criar um pipeline

1. Crie uma pasta dentro de `pipelines/`, por exemplo `pipelines/meu_etl/`.
2. Crie o arquivo `config.yaml` dentro dessa pasta:

```yaml
description: "Descrição resumida do ETL"
enabled: true
timeout: 600
retries: 1
retry_delay: 30
trigger:
  type: interval
  minutes: 30
params:
  tabela_destino: minha_tabela
```

3. Crie o arquivo `pipeline.py` com a função `run(ctx)`:

```python
import pandas as pd
from core.context import Context


def run(ctx: Context) -> None:
    ctx.log("Iniciando processamento...")

    # Exemplo com arquivo de entrada (gatilho file ou upload)
    if ctx.input_file:
        df = pd.read_csv(ctx.input_file)
    else:
        df = pd.DataFrame([{"id": 1, "valor": 100.0}])

    # Saída em arquivo tratado (data/output/<pipeline>/)
    saida = ctx.output_dir / "resultado.csv"
    df.to_csv(saida, index=False)
    ctx.log(f"Arquivo gerado em {saida}")

    # Saída opcional em banco de dados
    if ctx.has_db:
        tabela = ctx.params.get("tabela_destino", "tabela_padrao")
        with ctx.engine.begin() as conn:
            df.to_sql(tabela, conn, if_exists="append", index=False)
```

4. Novos pipelines e alterações de gatilho em `config.yaml` são detectados automaticamente pelo `engine.py` em até 15 segundos (e aparecem imediatamente no painel).

### Referência do objeto `Context` (`ctx`)

| Atributo / Método | Tipo | Descrição |
| --- | --- | --- |
| `ctx.pipeline` | `str` | Nome do pipeline em execução (nome da pasta). |
| `ctx.run_id` | `int` | Identificador único da execução atual no banco. |
| `ctx.input_file` | `Path \| None` | Caminho do arquivo recebido (por pasta monitorada ou upload no painel). |
| `ctx.output_dir` | `Path` | Diretório dedicado de saída (`data/output/<pipeline>/`), criado automaticamente. |
| `ctx.params` | `dict[str, Any]` | Dicionário `params` definido no `config.yaml` do pipeline. |
| `ctx.log(msg)` | `None` | Registra mensagem com carimbo de data/hora e *flush* imediato no log da execução. |
| `ctx.has_db` | `bool` | Indica se `TARGET_DB_URL` está configurada no ambiente. |
| `ctx.engine` | `Engine` | Engine SQLAlchemy pronta para o banco configurado em `TARGET_DB_URL`. |

### Nota sobre rollback em banco de dados

Sempre envolva gravações no banco de destino dentro de `with ctx.engine.begin() as conn:`. Caso ocorra qualquer exceção durante o bloco, o SQLAlchemy desfaz (`ROLLBACK`) toda a transação automaticamente, evitando cargas parciais ou duplicadas em retentativas.

### Tabela de gatilhos (`trigger`)

| `trigger.type` | Campos suportados | Comportamento |
| --- | --- | --- |
| `manual` | — | Executa apenas ao clicar em **Executar agora** ou enviar comando manual. |
| `interval` | `hours`, `minutes`, `seconds` | Roda periodicamente. Se todos forem `0`/omitidos, usa `1` minuto. |
| `cron` | `expression` (ex: `"0 7 * * 1-5"`) | Expressão crontab padrão (5 campos). |
| `fixed` | `times` (ex: `["06:00", "18:00"]`) | Executa diariamente nos horários fixos informados. |
| `file` | `pattern` (ex: `"*.csv"` ou `"*.*"`) | Monitora `INBOX_DIR/<pipeline>/`, ignora `~$`/`.` e arquivos modificados há menos de 5 s; move para `processed/` ou `failed/` após rodar. |
| `after` | `pipeline` (nome de outro pipeline) | Dispara automaticamente quando o pipeline indicado termina com `success`. |

---

## Variáveis de ambiente (`.env`)

Todas as configurações abaixo são opcionais e possuem valores padrão seguros:

| Variável | Padrão | Descrição |
| --- | --- | --- |
| `TARGET_DB_URL` | *(vazio)* | URL SQLAlchemy do banco de destino (PostgreSQL, SQL Server, SQLite etc.). |
| `INBOX_DIR` | `data/inbox` | Pasta monitorada para gatilhos `file` (aceita caminho local ou UNC de rede). |
| `MAESTRO_DATA_DIR` | `data/` | Sobrescreve o diretório raiz de dados (`maestro.db`, `logs/`, `output/`, etc.). |
| `MAESTRO_PIPELINES_DIR` | `pipelines/` | Sobrescreve o diretório onde os pipelines são descobertos. |
| `MAX_WORKERS` | `4` | Quantidade máxima de pipelines executando simultaneamente. |
| `FILE_POLL_SECONDS` | `10` | Intervalo em segundos da varredura de novos arquivos na pasta `inbox`. |
| `MAX_UPLOAD_MB` | `25` | Tamanho máximo (em MB) aceito para uploads de planilhas no painel. |
| `GEMINI_API_KEY` | *(vazio)* | Chave da API Google Gemini para o agente classificador de retrancas. |
| `GEMINI_MODEL` | `gemini-3.5-flash` | Modelo Gemini padrão usado pelo agente (`gemini-3.5-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-pro-preview`). |
| `ALERT_WEBHOOK_URL` | *(vazio)* | URL de Webhook compatível com Microsoft Teams ou Slack para alertas de erro. |
| `SMTP_HOST` | *(vazio)* | Servidor SMTP para envio de alertas por e-mail (via STARTTLS). |
| `SMTP_PORT` | `587` | Porta do servidor SMTP. |
| `SMTP_USER` / `SMTP_PASS` | *(vazio)* | Credenciais de autenticação SMTP. |
| `SMTP_FROM` | `SMTP_USER` / `maestro@localhost` | Endereço remetente dos alertas por e-mail. |
| `ALERT_EMAIL_TO` | *(vazio)* | Destinatários de alerta separados por vírgula. |

---

## Testes e qualidade

A suíte automatizada cobre persistência SQLite, validação de `config.yaml`, execução isolada em subprocesso, sincronização dinâmica do motor e renderização das páginas Streamlit via `AppTest`, tudo em diretórios temporários isolados (sem tocar na pasta `data/` real).

```bash
# Usando a biblioteca padrão (sem dependências extras)
python -m unittest discover -s tests -v
```

Caso queira usar ferramentas de desenvolvimento (`pytest`, `ruff`, `mypy`):

```bash
pip install -e ".[dev]"
pytest
ruff check .
mypy .
```

Os testes também são executados automaticamente a cada `push` ou `pull_request` na branch `main` via GitHub Actions (`.github/workflows/ci.yml`).

---

## Checklist para hospedar na rede

- [ ] **Expor o painel na rede local:** inicie o Streamlit com `streamlit run app.py --server.address 0.0.0.0 --server.port 8501` (ou passe esses argumentos para `run.bat` / `run.sh`).
- [ ] **Pasta de entrada compartilhada (`INBOX_DIR`):** aponte `INBOX_DIR` no `.env` para o compartilhamento de rede (ex.: `\\servidor\dados\inbox_etl` no Windows ou `/mnt/rede/inbox_etl` no Linux) com permissão de leitura, escrita e movimentação para a conta do serviço.
- [ ] **Rodar como serviço do sistema:**
  - **Windows:** cadastre dois serviços com o **NSSM** (`nssm install MaestroEngine` rodando `.venv\Scripts\python.exe engine.py` e `nssm install MaestroPainel` rodando `.venv\Scripts\python.exe -m streamlit run app.py --server.address 0.0.0.0`), ambos com diretório de trabalho na raiz do projeto.
  - **Linux:** crie duas units `systemd` (`maestro-engine.service` e `maestro-app.service`) com `Restart=always`.
- [ ] **Segurança e acesso:** o painel já inclui proteções em `core/security.py` (validação contra *path traversal*, mascaramento automático de segredos em logs/alertas, limite de upload, validação de identificadores SQL e neutralização de *formula injection* em Excel/CSV; veja [`SECURITY.md`](SECURITY.md)). Como não há login nativo habilitado por padrão, restrinja o acesso pela rede/firewall da empresa (ou coloque atrás de um proxy reverso Nginx/IIS/Caddy com HTTPS + autenticação, VPN ou OIDC nativo do Streamlit).
- [ ] **Backup:** faça backup periódico da pasta `data/` (banco `maestro.db`, logs, arquivos processados e saídas) e do arquivo `.env`.
