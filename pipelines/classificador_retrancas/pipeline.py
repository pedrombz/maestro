"""Pipeline Maestro: Agente de classificação temática de retrancas (CSV/XLSX)."""

from __future__ import annotations

from core.context import Context
from core.security import safe_resolve_under, sanitize_filename, validate_sql_identifier
from core.retranca_agent import (
    DEFAULT_BATCH_SIZE,
    GeminiClassifierClient,
    RetrancaAgent,
    detect_optional_column,
    detect_retranca_column,
    export_to_csv_bytes,
    export_to_excel_bytes,
    read_table,
)


def run(ctx: Context) -> None:
    if ctx.input_file is None:
        raise ValueError(
            "Nenhum arquivo de entrada informado. Envie uma planilha (.xlsx/.csv) "
            "pela pasta inbox, pelo painel Pipelines ou pela página Classificador."
        )

    ctx.log(f"Lendo base de entrada: {ctx.input_file}")
    sheet_param = ctx.params.get("aba_excel", 0)
    df = read_table(ctx.input_file, ctx.input_file.name, sheet_name=sheet_param)
    ctx.log(f"Base carregada: {len(df)} linha(s) e {len(df.columns)} coluna(s).")

    configured_col = str(ctx.params.get("coluna_retranca") or "").strip()
    retranca_col = (
        configured_col if configured_col in df.columns else detect_retranca_column(df)
    )
    exclude = {retranca_col}
    programa_col = detect_optional_column(
        df, ("programa", "emissora", "canal"), exclude=exclude
    )
    if programa_col:
        exclude.add(programa_col)
    data_col = detect_optional_column(df, ("data", "dia", "exibicao"), exclude=exclude)
    if data_col:
        exclude.add(data_col)
    trecho_col = detect_optional_column(
        df, ("trecho", "transcricao", "audio", "texto_audio"), exclude=exclude
    )

    default_programa = (
        str(ctx.params.get("programa_padrao") or "").strip()
        or str(retranca_col).strip()
        or ctx.input_file.stem
    )
    ctx.log(
        f"Coluna de retranca: '{retranca_col}' | Programa padrão: '{default_programa}' "
        f"| Extras detectadas -> programa={programa_col}, data={data_col}, trecho={trecho_col}"
    )

    model = str(ctx.params.get("modelo") or "").strip() or None
    batch_size = int(ctx.params.get("tamanho_lote") or DEFAULT_BATCH_SIZE)
    use_fast_path = bool(ctx.params.get("fast_path_estrutura", True))
    enable_review = bool(ctx.params.get("revisao_automatica", True))

    client = GeminiClassifierClient(model=model)
    agent = RetrancaAgent(
        client,
        batch_size=batch_size,
        use_fast_path=use_fast_path,
        enable_review_pass=enable_review,
    )

    result = agent.classify_dataframe(
        df,
        retranca_col,
        programa_col=programa_col,
        data_col=data_col,
        trecho_col=trecho_col,
        default_programa=default_programa,
        progress_callback=lambda step, detail, _frac: ctx.log(f"[{step}] {detail}"),
    )

    stem = sanitize_filename(ctx.input_file.stem, fallback="base")
    xlsx_path = safe_resolve_under(ctx.output_dir, ctx.output_dir / f"{stem}_classificado.xlsx")
    csv_path = safe_resolve_under(ctx.output_dir, ctx.output_dir / f"{stem}_classificado.csv")
    csv_sep = str(ctx.params.get("csv_sep") or ";")

    xlsx_path.write_bytes(
        export_to_excel_bytes(result.df_rows, result.df_blocks, result.df_summary)
    )
    csv_path.write_bytes(export_to_csv_bytes(result.df_rows, sep=csv_sep))

    ctx.log(f"Excel classificado salvo em: {xlsx_path}")
    ctx.log(f"CSV classificado salvo em: {csv_path}")
    ctx.log(
        "Resumo final -> "
        f"linhas={result.stats['total_linhas']}, "
        f"blocos={result.stats['total_blocos']} "
        f"(fast-path={result.stats['blocos_fast_path']}, llm={result.stats['blocos_llm']}), "
        f"pautas={result.stats['pautas_distintas']}, "
        f"revisão humana={result.stats['pendentes_revisao_humana']}"
    )

    tabela = validate_sql_identifier(
        str(ctx.params.get("tabela_destino") or "retrancas_classificadas")
    )
    if ctx.has_db:
        ctx.log(f"Gravando {len(result.df_rows)} registros na tabela '{tabela}'...")
        with ctx.engine.begin() as conn:
            result.df_rows.to_sql(tabela, conn, if_exists="append", index=False)
        ctx.log("Gravação no banco concluída com sucesso.")
    else:
        ctx.log("TARGET_DB_URL não configurada; etapa de gravação no banco pulada.")
