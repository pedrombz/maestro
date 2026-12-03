# Maestro

Orquestrador leve de pipelines ETL em Python com painel de observabilidade em Streamlit (identidade visual Jangadeiro) e persistência em SQLite (modo WAL), projetado para rodar sem Docker e sem infraestrutura externa.

---

## Como rodar

### 1. Configuração inicial (opcional)

Copie `.env.example` para `.env` e ajuste apenas o que precisar (banco de destino, pasta `INBOX_DIR` em rede, alertas por e-mail/webhook):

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

1. **`engine.py`**: mantém o scheduler (`APScheduler BackgroundScheduler`) com sincronização automática de `config.yaml` a cada 15 segundos, o monitor de pastas (`INBOX_DIR`), o `ThreadPoolExecutor` com trava por pipeline (impede execuções paralelas do mesmo pipeline) e o executor isolado por subprocesso (`core/worker.py`).
2. **`app.py`**: painel multipágina em Streamlit somente de leitura/comando (`Visão geral`, `Pipelines`, `Execuções e logs`). Como o Streamlit reexecuta o script a cada interação do usuário, o scheduler não vive dentro dele; ações manuais (**Executar agora**, **Reexecutar** e envio de arquivos) inserem registros na tabela `commands`, consumidos pelo `engine.py` a cada 2 segundos.

```text
maestro/
  app.py                    # Entrada do painel Streamlit (navegação multipágina)
  app_pages/                # Páginas do painel (Visão geral, Pipelines, Execuções e logs)
  ui/                       # Formatadores em português, badges, gráficos e visualizador de logs
  assets/                   # Logo e ícone da marca
  .streamlit/               # Tema claro/escuro e configurações visuais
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
  samples/                  # Arquivos de exemplo
  tests/                    # Suíte de testes unitários e de UI (unittest / pytest)
  data/                     # Criada automaticamente (banco, logs, output, processed, failed, inbox)
```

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

### Nota sobre rollback em banco de dados

Sempre envolva gravações no banco de destino dentro de `with ctx.engine.begin() as conn:`. Caso ocorra qualquer exceção durante o bloco, o SQLAlchemy desfaz (`ROLLBACK`) toda a transação automaticamente, evitando cargas parciais ou duplicadas em retentativas.

---

## Tabela de gatilhos (`trigger`)

| `trigger.type` | Campos suportados | Comportamento |
| --- | --- | --- |
| `manual` | — | Executa apenas ao clicar em **Executar agora** ou enviar comando manual. |
| `interval` | `hours`, `minutes`, `seconds` | Roda periodicamente. Se todos forem `0`/omitidos, usa `1` minuto. |
| `cron` | `expression` (ex: `"0 7 * * 1-5"`) | Expressão crontab padrão (5 campos). |
| `fixed` | `times` (ex: `["06:00", "18:00"]`) | Executa diariamente nos horários fixos informados. |
| `file` | `pattern` (ex: `"*.csv"` ou `"*.*"`) | Monitora `INBOX_DIR/<pipeline>/`, ignora `~$`/`.` e arquivos modificados há menos de 5 s; move para `processed/` ou `failed/` após rodar. |
| `after` | `pipeline` (nome de outro pipeline) | Dispara automaticamente quando o pipeline indicado termina com `success`. |

---

## Testes

Execute toda a suíte de testes unitários e de interface (sem alterar os dados reais de `data/`):

```bash
python -m unittest discover -s tests -v
```

Caso tenha `pytest` instalado (`pip install -e ".[dev]"`):

```bash
pytest
```

---

## Checklist para hospedar na rede

- [ ] **Expor o painel na rede local:** inicie o Streamlit com `streamlit run app.py --server.address 0.0.0.0 --server.port 8501` (ou passe esses argumentos para `run.bat` / `run.sh`).
- [ ] **Pasta de entrada compartilhada (`INBOX_DIR`):** aponte `INBOX_DIR` no `.env` para o compartilhamento de rede (ex.: `\\servidor\dados\inbox_etl` no Windows ou `/mnt/rede/inbox_etl` no Linux) com permissão de leitura, escrita e movimentação para a conta do serviço.
- [ ] **Rodar como serviço do sistema:**
  - **Windows:** cadastre dois serviços com o **NSSM** (`nssm install MaestroEngine` rodando `.venv\Scripts\python.exe engine.py` e `nssm install MaestroPainel` rodando `.venv\Scripts\python.exe -m streamlit run app.py --server.address 0.0.0.0`), ambos com diretório de trabalho na raiz do projeto.
  - **Linux:** crie duas units `systemd` (`maestro-engine.service` e `maestro-app.service`) com `Restart=always`.
- [ ] **Segurança e acesso:** o painel não possui tela de login nativa. Restrinja o acesso pela rede/firewall da empresa (ou coloque atrás de um proxy reverso Nginx/IIS/Caddy com autenticação ou VPN).
- [ ] **Backup:** faça backup periódico da pasta `data/` (banco `maestro.db`, logs, arquivos processados e saídas) e do arquivo `.env`.
