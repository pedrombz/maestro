# Política de Segurança · Maestro

## Boas práticas adotadas no projeto

- **Segredos fora do Git:** `.env`, `.streamlit/secrets.toml`, banco SQLite e logs locais (`data/`) estão no `.gitignore`. Use `.env.example` apenas como modelo sem valores reais.
- **Mascaramento automático de credenciais:** `core/security.py` (`redact_secrets`) mascara chaves de API (`GEMINI_API_KEY`, `AIza...`, `AQ....`, `sk-...`), cabeçalhos `Authorization`/`x-goog-api-key` e senhas em URLs de banco antes de gravar erros no SQLite, exibir mensagens ou disparar alertas por Webhook/SMTP.
- **Proteção contra Path Traversal:** nomes de pipelines são validados com expressão regular estrita (`validate_pipeline_name`), nomes de arquivos enviados são higienizados (`sanitize_filename`) e caminhos de escrita/download são verificados com `safe_resolve_under`.
- **Proteção contra Formula Injection (CSV/Excel):** células de texto iniciadas com `=`, `+`, `-`, `@`, `\t` ou `\r` são neutralizadas na exportação (`sanitize_dataframe_for_export`) para impedir execução indesejada de fórmulas ao abrir planilhas no Excel.
- **Validação de identificadores SQL e tamanho de upload:** nomes de tabelas configurados em `params.tabela_destino` passam por `validate_sql_identifier`, e uploads respeitam `MAX_UPLOAD_MB` (padrão `25 MB`) tanto no servidor Streamlit quanto na camada Python.
- **Isolamento de execução:** cada pipeline roda em subprocesso dedicado (`core.worker`) com timeout configurável e gravações em banco transacionais (`with ctx.engine.begin()`).

## Recomendações para hospedagem em rede

1. **Restrinja o acesso ao painel:** execute atrás de um proxy reverso (Nginx, Caddy, IIS) com HTTPS + autenticação (ou VPN corporativa), ou habilite OIDC nativo do Streamlit (`st.login` / `[auth]` em `.streamlit/secrets.toml`).
2. **Rotacione chaves de API periodicamente:** caso uma chave seja exposta acidentalmente em capturas de tela, logs externos ou chats, revogue-a imediatamente no Google AI Studio / Google Cloud Console e gere uma nova no `.env`.
3. **Permissões mínimas:** execute os serviços `engine.py` e `app.py` com uma conta de sistema dedicada que tenha permissão apenas na pasta do projeto e na pasta `INBOX_DIR`.
