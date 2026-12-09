"""Página Classificador: importação de base, agente IA de retrancas, revisão e exportação."""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

import config
from core.retranca_agent import (
    CATEGORIAS_NAO_EDITORIAIS,
    CATEGORIAS_PERMITIDAS,
    DEFAULT_BATCH_SIZE,
    GEMINI_MODELS,
    ClassificationResult,
    GeminiClassifierClient,
    RetrancaAgent,
    apply_block_edits_to_rows,
    build_blocks,
    detect_optional_column,
    detect_retranca_column,
    export_to_csv_bytes,
    export_to_excel_bytes,
    list_excel_sheets,
    load_classification_from_excel,
    read_table,
)
from core.security import (
    redact_secrets,
    safe_resolve_under,
    sanitize_filename,
    validate_upload_size,
)
from ui.helpers import display_path, render_page_header

SAMPLE_PATH = config.BASE_DIR / "samples" / "retrancas_exemplo.csv"
OUTPUT_SUBDIR = config.OUTPUT_DIR / "classificador_retrancas"
NONE_OPTION = "Nenhuma"


def _source_signature(name: str, payload: bytes) -> str:
    digest = hashlib.sha256(payload).hexdigest()[:12]
    return f"{name}:{digest}"


def _list_saved_outputs(limit: int = 10) -> list[Path]:
    if not OUTPUT_SUBDIR.is_dir():
        return []
    files = [
        p
        for p in OUTPUT_SUBDIR.iterdir()
        if p.is_file() and p.suffix.lower() in {".xlsx", ".csv"}
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[:limit]


def _list_saved_workbooks(limit: int = 12) -> list[Path]:
    if not OUTPUT_SUBDIR.is_dir():
        return []
    files = [
        p
        for p in OUTPUT_SUBDIR.iterdir()
        if p.is_file() and p.suffix.lower() == ".xlsx" and not p.name.startswith("~$")
    ]
    files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return files[:limit]


def _load_saved_workbook_into_state(path: Path) -> None:
    safe_path = safe_resolve_under(OUTPUT_SUBDIR, path)
    result = load_classification_from_excel(safe_path)
    mtime_label = datetime.fromtimestamp(safe_path.stat().st_mtime).strftime(
        "%d/%m/%Y %H:%M"
    )
    clean_stem = safe_path.stem.removesuffix("_classificado")
    st.session_state["clf_result"] = result
    st.session_state["clf_result_meta"] = {
        "source_name": safe_path.name,
        "stem": clean_stem,
        "model": "histórico salvo",
        "saved_xlsx": str(safe_path),
        "loaded_from_history": True,
        "saved_at": mtime_label,
    }
    if "clf_blocks_editor" in st.session_state:
        del st.session_state["clf_blocks_editor"]


def _render_category_chart(df_summary: pd.DataFrame) -> None:
    if df_summary.empty:
        return

    chart_df = (
        df_summary[["categoria", "minutos", "blocos", "pautas_distintas"]]
        .sort_values(by="minutos", ascending=True)
        .reset_index(drop=True)
    )
    top_row = df_summary.iloc[0]
    total_min = int(df_summary["minutos"].sum())
    alt_text = (
        f"Distribuição de {total_min} minutos por categoria; "
        f"maior volume em {top_row['categoria']} com {int(top_row['minutos'])} minutos"
    )
    chart_height = max(240, 60 + 28 * len(chart_df))

    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
            "grid": {"left": 180, "right": 36, "top": 12, "bottom": 28},
            "dataset": {"source": chart_df},
            "xAxis": {"type": "value", "name": "Minutos"},
            "yAxis": {"type": "category"},
            "series": [
                {
                    "type": "bar",
                    "name": "Minutos",
                    "encode": {
                        "x": "minutos",
                        "y": "categoria",
                        "tooltip": ["minutos", "blocos", "pautas_distintas"],
                    },
                    "label": {"show": True, "position": "right"},
                }
            ],
        },
        height=chart_height,
        alt=alt_text,
    )


render_page_header(
    "Classificador de retrancas",
    "Importe uma planilha em Excel ou CSV, execute o agente de classificação temática e extraia a base pronta em Excel ou CSV.",
    show_status=False,
)

# Estado inicial da sessão + restauração automática da última emissão/importação salva
st.session_state.setdefault("clf_use_sample", False)
st.session_state.setdefault("clf_result", None)
st.session_state.setdefault("clf_result_meta", None)
st.session_state.setdefault("clf_auto_loaded", False)

saved_workbooks = _list_saved_workbooks(limit=12)
if (
    st.session_state["clf_result"] is None
    and not st.session_state["clf_auto_loaded"]
    and saved_workbooks
):
    st.session_state["clf_auto_loaded"] = True
    try:
        _load_saved_workbook_into_state(saved_workbooks[0])
    except Exception:
        pass

with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("1. Importar base e configurar agente", icon=":material/upload_file:", anchor=False)
        with st.container(horizontal=True, horizontal_alignment="right", width="content"):
            if SAMPLE_PATH.is_file():
                if st.button(
                    "Usar base de exemplo",
                    icon=":material/science:",
                    type="secondary",
                    key="clf_load_sample_btn",
                    help="Carrega o arquivo samples/retrancas_exemplo.csv para testar o fluxo.",
                ):
                    st.session_state["clf_use_sample"] = True
                    st.session_state["clf_result"] = None
                    st.session_state["clf_result_meta"] = None

    uploaded = st.file_uploader(
        "Selecione uma planilha Excel (.xlsx, .xls) ou CSV (.csv)",
        type=["xlsx", "xls", "csv"],
        key="clf_file_uploader",
        help="Aceita bases com uma única coluna de retrancas (ex.: CONTEÚDO DO SBT) ou bases completas com múltiplas colunas.",
    )

    source_name: str | None = None
    source_bytes: bytes | None = None
    if uploaded is not None:
        source_name = str(uploaded.name)
        source_bytes = uploaded.getvalue()
        st.session_state["clf_use_sample"] = False
    elif st.session_state.get("clf_use_sample") and SAMPLE_PATH.is_file():
        source_name = SAMPLE_PATH.name
        source_bytes = SAMPLE_PATH.read_bytes()
        st.caption(
            f"Base de exemplo ativa: `{display_path(SAMPLE_PATH)}` "
            "(envie um arquivo acima para substituir)."
        )

    df_input: pd.DataFrame | None = None
    selected_sheet: str | int = 0
    if source_name and source_bytes is not None:
        try:
            validate_upload_size(len(source_bytes), config.MAX_UPLOAD_MB)
            sheets = list_excel_sheets(source_bytes, source_name)
            if len(sheets) > 1:
                selected_sheet = st.selectbox(
                    "Aba da planilha Excel",
                    options=sheets,
                    index=0,
                    key="clf_excel_sheet",
                )
            elif len(sheets) == 1:
                selected_sheet = sheets[0]

            df_input = read_table(source_bytes, source_name, sheet_name=selected_sheet)
        except Exception as exc:
            st.error(
                f"Não foi possível ler o arquivo `{source_name}`: {exc}",
                title="Erro na leitura da base",
                icon=":material/error:",
            )

    if df_input is not None:
        if df_input.empty or len(df_input.columns) == 0:
            st.warning(
                "A planilha selecionada está vazia ou não possui colunas válidas.",
                icon=":material/warning:",
            )
            df_input = None

    if df_input is not None and source_name and source_bytes is not None:
        all_cols = [str(c) for c in df_input.columns]
        auto_retranca = detect_retranca_column(df_input)
        auto_exclude = {auto_retranca}
        auto_prog = detect_optional_column(
            df_input, ("programa", "emissora", "canal"), exclude=auto_exclude
        )
        if auto_prog:
            auto_exclude.add(auto_prog)
        auto_data = detect_optional_column(
            df_input, ("data", "dia", "exibicao"), exclude=auto_exclude
        )
        if auto_data:
            auto_exclude.add(auto_data)
        auto_trecho = detect_optional_column(
            df_input, ("trecho", "transcricao", "audio", "texto_audio"), exclude=auto_exclude
        )

        col1, col2, col3 = st.columns([2, 2, 1.5], vertical_alignment="bottom")
        with col1:
            retranca_col = st.selectbox(
                "Coluna de retrancas",
                options=all_cols,
                index=all_cols.index(auto_retranca),
                key="clf_retranca_col",
                help="Coluna que contém os títulos/tarjas exibidos na tela.",
            )
        with col2:
            default_prog = str(retranca_col).strip() or Path(source_name).stem
            programa_padrao = st.text_input(
                "Nome do programa (padrão)",
                value=default_prog,
                key="clf_programa_padrao",
                help="Informado ao agente como contexto quando não há coluna de programa.",
            )
        with col3:
            default_model = (
                config.GEMINI_MODEL
                if config.GEMINI_MODEL in GEMINI_MODELS
                else GEMINI_MODELS[0]
            )
            selected_model = st.selectbox(
                "Modelo Gemini",
                options=list(GEMINI_MODELS),
                index=list(GEMINI_MODELS).index(default_model),
                key="clf_model",
                help="gemini-3.5-flash oferece o melhor equilíbrio entre precisão e velocidade; gemini-3.5-flash-lite é o mais rápido.",
            )

        # Estima blocos consecutivos imediatamente para transparência antes da chamada de API
        preview_blocks = build_blocks(
            df_input,
            retranca_col,
            programa_col=auto_prog,
            data_col=auto_data,
            trecho_col=auto_trecho,
            default_programa=programa_padrao.strip() or default_prog,
        )
        st.caption(
            f"Base `{source_name}`: **{len(df_input)} linha(s)**, **{len(all_cols)} coluna(s)** "
            f"e **{len(preview_blocks)} bloco(s) consecutivo(s)** detectados na coluna `{retranca_col}`."
        )

        optional_choices = [NONE_OPTION] + all_cols
        with st.expander("Opções avançadas do agente", icon=":material/tune:"):
            adv_c1, adv_c2, adv_c3 = st.columns(3)
            with adv_c1:
                sel_prog_col = st.selectbox(
                    "Coluna de programa (opcional)",
                    options=optional_choices,
                    index=optional_choices.index(auto_prog) if auto_prog in optional_choices else 0,
                    key="clf_prog_col",
                )
            with adv_c2:
                sel_data_col = st.selectbox(
                    "Coluna de data (opcional)",
                    options=optional_choices,
                    index=optional_choices.index(auto_data) if auto_data in optional_choices else 0,
                    key="clf_data_col",
                )
            with adv_c3:
                sel_trecho_col = st.selectbox(
                    "Coluna de transcrição / trecho (opcional)",
                    options=optional_choices,
                    index=optional_choices.index(auto_trecho) if auto_trecho in optional_choices else 0,
                    key="clf_trecho_col",
                )

            opt_c1, opt_c2, opt_c3 = st.columns(3, vertical_alignment="center")
            with opt_c1:
                batch_size = st.slider(
                    "Blocos por lote",
                    min_value=10,
                    max_value=80,
                    value=DEFAULT_BATCH_SIZE,
                    step=5,
                    key="clf_batch_size",
                )
            with opt_c2:
                use_fast_path = st.toggle(
                    "Filtro rápido (Estrutura, Break e Merchan)",
                    value=True,
                    key="clf_fast_path",
                    help="Classifica ABERTURA/ENCERRAMENTO/DESTAQUES como Estrutura, BREAK como Break e MERCHAN como Merchan sem gastar tokens.",
                )
            with opt_c3:
                enable_review = st.toggle(
                    "2ª passada para confiança < 0,7",
                    value=True,
                    key="clf_review_pass",
                    help="Reavalia blocos incertos usando os temas e pauta_id dos blocos vizinhos.",
                )

        # Verificação da chave da API Gemini
        env_key_present = bool(config.GEMINI_API_KEY)
        if env_key_present:
            st.caption(
                ":green-badge[:material/key: GEMINI_API_KEY configurada no .env] "
                "Pronto para classificar."
            )
            effective_api_key = config.GEMINI_API_KEY
        else:
            effective_api_key = st.text_input(
                "Chave da API Google Gemini (GEMINI_API_KEY)",
                type="password",
                key="clf_api_key_input",
                placeholder="Cole sua chave do Google AI Studio ou configure GEMINI_API_KEY no .env",
                help="A chave fica apenas na memória desta sessão e não é gravada em disco.",
            ).strip()

        run_clicked = st.button(
            "Classificar base com agente",
            icon=":material/auto_awesome:",
            type="primary",
            key="clf_run_btn",
        )

        if run_clicked:
            if not effective_api_key:
                st.error(
                    "Informe sua chave `GEMINI_API_KEY` acima (ou configure no arquivo `.env`) "
                    "antes de iniciar a classificação.",
                    title="Chave da API ausente",
                    icon=":material/key_off:",
                )
            else:
                prog_col_final = None if sel_prog_col == NONE_OPTION else sel_prog_col
                data_col_final = None if sel_data_col == NONE_OPTION else sel_data_col
                trecho_col_final = None if sel_trecho_col == NONE_OPTION else sel_trecho_col

                progress_bar = st.progress(0.0, text="Preparando agente...")
                try:
                    with st.status(
                        f"Executando agente classificador ({selected_model})...",
                        expanded=True,
                    ) as status:
                        def _on_progress(step: str, detail: str, frac: float) -> None:
                            progress_bar.progress(frac, text=f"{step} — {detail}")
                            st.write(f"**{step}:** {detail}")

                        client = GeminiClassifierClient(
                            api_key=effective_api_key,
                            model=selected_model,
                        )
                        agent = RetrancaAgent(
                            client,
                            batch_size=batch_size,
                            use_fast_path=use_fast_path,
                            enable_review_pass=enable_review,
                        )
                        result = agent.classify_dataframe(
                            df_input,
                            retranca_col,
                            programa_col=prog_col_final,
                            data_col=data_col_final,
                            trecho_col=trecho_col_final,
                            default_programa=programa_padrao.strip() or default_prog,
                            progress_callback=_on_progress,
                        )

                        # Salva cópia automática na pasta de saída do Maestro (caminho validado)
                        OUTPUT_SUBDIR.mkdir(parents=True, exist_ok=True)
                        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                        stem = sanitize_filename(Path(source_name).stem, fallback="base")
                        saved_xlsx = safe_resolve_under(
                            OUTPUT_SUBDIR, OUTPUT_SUBDIR / f"{stem}_{stamp}_classificado.xlsx"
                        )
                        saved_csv = safe_resolve_under(
                            OUTPUT_SUBDIR, OUTPUT_SUBDIR / f"{stem}_{stamp}_classificado.csv"
                        )
                        saved_xlsx.write_bytes(
                            export_to_excel_bytes(
                                result.df_rows, result.df_blocks, result.df_summary
                            )
                        )
                        saved_csv.write_bytes(
                            export_to_csv_bytes(result.df_rows, sep=";")
                        )
                        st.write(
                            f"**Saída salva:** `{display_path(saved_xlsx)}` e `{display_path(saved_csv)}`"
                        )
                        status.update(
                            label="Classificação concluída com sucesso!",
                            state="complete",
                            expanded=False,
                        )

                    st.session_state["clf_result"] = result
                    st.session_state["clf_result_meta"] = {
                        "source_name": source_name,
                        "source_sig": _source_signature(source_name, source_bytes),
                        "stem": Path(source_name).stem,
                        "model": selected_model,
                        "saved_xlsx": str(saved_xlsx),
                        "saved_csv": str(saved_csv),
                    }
                    # Reseta editor ao carregar uma nova classificação
                    if "clf_blocks_editor" in st.session_state:
                        del st.session_state["clf_blocks_editor"]
                    st.rerun()
                except Exception as exc:
                    progress_bar.empty()
                    st.error(
                        redact_secrets(str(exc)),
                        title="Falha na execução do agente",
                        icon=":material/error:",
                    )

# ------------------------------------------------------------------------------
# Área de resultados: métricas, exportação, gráfico e revisão interativa
# ------------------------------------------------------------------------------
stored_result: ClassificationResult | None = st.session_state.get("clf_result")
stored_meta: dict[str, Any] | None = st.session_state.get("clf_result_meta")

if stored_result is not None and stored_meta is not None:
    # Placeholder no topo preenchido após o data_editor para refletir edições no mesmo rerun
    top_summary_slot = st.container()

    with st.container(border=True):
        st.subheader(
            "2. Revisar e ajustar classificações por bloco",
            icon=":material/edit_note:",
            anchor=False,
        )
        st.caption(
            "Altere qualquer categoria, subcategoria ou `pauta_id` diretamente na tabela abaixo. "
            "As edições são aplicadas automaticamente em todas as linhas da base e nos arquivos para download."
        )

        disabled_cols = [
            col
            for col in ("bloco_id", "programa", "data", "retranca", "minutos", "revisao_humana")
            if col in stored_result.df_blocks.columns
        ]
        edited_blocks = st.data_editor(
            stored_result.df_blocks,
            key="clf_blocks_editor",
            num_rows="fixed",
            hide_index=True,
            disabled=disabled_cols,
            column_config={
                "bloco_id": st.column_config.NumberColumn("Bloco", format="#%d", width="small"),
                "programa": st.column_config.TextColumn("Programa", width="small"),
                "data": st.column_config.TextColumn("Data", width="small"),
                "retranca": st.column_config.TextColumn("Retranca", width="large", pinned=True),
                "minutos": st.column_config.NumberColumn("Min", format="%d", width="small"),
                "categoria": st.column_config.SelectboxColumn(
                    "Categoria",
                    options=list(CATEGORIAS_PERMITIDAS),
                    required=True,
                    width="medium",
                ),
                "subcategoria": st.column_config.TextColumn("Subcategoria", width="medium"),
                "pauta_id": st.column_config.TextColumn("Pauta ID", width="medium"),
                "confianca": st.column_config.ProgressColumn(
                    "Confiança",
                    min_value=0.0,
                    max_value=1.0,
                    format="%.2f",
                    width="small",
                ),
                "revisao_humana": st.column_config.CheckboxColumn("Revisar?", width="small"),
            },
            alt="Tabela editável de blocos classificados com categoria, subcategoria, pauta e confiança",
        )

    final_rows, final_blocks, final_summary = apply_block_edits_to_rows(
        stored_result.df_rows, edited_blocks
    )
    review_pending = int(final_blocks["revisao_humana"].sum()) if not final_blocks.empty else 0
    distinct_pautas = (
        int(
            final_blocks.loc[
                ~final_blocks["categoria"].isin(CATEGORIAS_NAO_EDITORIAIS), "pauta_id"
            ].nunique()
        )
        if not final_blocks.empty
        else 0
    )

    with top_summary_slot:
        with st.container(border=True):
            with st.container(horizontal=True, vertical_alignment="center"):
                with st.container(gap="xxsmall"):
                    st.subheader(
                        f"Resultado · {stored_meta['source_name']}",
                        icon=":material/analytics:",
                        anchor=False,
                    )
                    if stored_meta.get("loaded_from_history"):
                        st.caption(
                            f":blue-badge[:material/history: Última emissão carregada · {stored_meta.get('saved_at', '')}] "
                            f"{stored_result.stats['total_linhas']} linha(s) e {len(final_blocks)} bloco(s) "
                            f"restaurados de `{display_path(Path(stored_meta['saved_xlsx']))}`."
                        )
                    else:
                        st.caption(
                            f"Modelo `{stored_meta['model']}` · "
                            f"{stored_result.stats['blocos_fast_path']} bloco(s) em fast-path, "
                            f"{stored_result.stats['blocos_llm']} enviado(s) ao modelo, "
                            f"{stored_result.stats['blocos_revisados_agente']} reavaliado(s) na 2ª passada."
                        )

            with st.grid(4, min_column_width=175, gap="small"):
                st.metric(
                    "Linhas na base",
                    stored_result.stats["total_linhas"],
                    delta_description=f"{stored_result.stats['linhas_classificadas']} classificadas",
                    icon=":material/table_rows:",
                    border=True,
                    height="stretch",
                )
                st.metric(
                    "Blocos únicos",
                    len(final_blocks),
                    delta_description=(
                        f"{stored_result.stats['lotes_llm']} lote(s) LLM"
                        if stored_result.stats.get("lotes_llm", 0) > 0
                        else f"{stored_result.stats['blocos_llm']} bloco(s) editoriais"
                    ),
                    icon=":material/view_agenda:",
                    border=True,
                    height="stretch",
                )
                st.metric(
                    "Pautas editoriais",
                    distinct_pautas,
                    delta_description="excluindo Estrutura, Break e Merchan",
                    icon=":material/newspaper:",
                    border=True,
                    height="stretch",
                )
                st.metric(
                    "Itens para revisão",
                    review_pending,
                    delta_description=(
                        "confiança abaixo de 0,70"
                        if review_pending > 0
                        else "todos com alta confiança"
                    ),
                    icon=":material/rate_review:",
                    border=True,
                    height="stretch",
                )

            # Barra de extração em Excel e CSV
            st.markdown("**Extrair base classificada**")
            exp_c1, exp_c2, exp_c3 = st.columns([1.4, 1.4, 1.6], vertical_alignment="bottom")
            with exp_c3:
                csv_sep_label = st.segmented_control(
                    "Separador do CSV",
                    options=["; (Excel PT-BR)", ", (Padrão)"],
                    default="; (Excel PT-BR)",
                    required=True,
                    key="clf_csv_sep",
                )
            csv_sep = ";" if str(csv_sep_label).startswith(";") else ","

            stem = str(stored_meta["stem"])
            xlsx_bytes = export_to_excel_bytes(final_rows, final_blocks, final_summary)
            csv_bytes = export_to_csv_bytes(final_rows, sep=csv_sep)

            with exp_c1:
                st.download_button(
                    "Baixar Excel (.xlsx)",
                    data=xlsx_bytes,
                    file_name=f"{stem}_classificado.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    icon=":material/download:",
                    type="primary",
                    width="stretch",
                    key="clf_dl_xlsx",
                    help="Workbook formatado com 3 abas: Base Classificada, Resumo por Blocos e Resumo por Categoria.",
                )
            with exp_c2:
                st.download_button(
                    "Baixar CSV (.csv)",
                    data=csv_bytes,
                    file_name=f"{stem}_classificado.csv",
                    mime="text/csv",
                    icon=":material/download:",
                    type="secondary",
                    width="stretch",
                    key="clf_dl_csv",
                    help="Base completa linha a linha em UTF-8 com BOM (abre acentos corretamente no Excel).",
                )

            if review_pending > 0:
                st.info(
                    f"Existem **{review_pending} bloco(s)** com confiança inferior a 0,70 "
                    "(marcados na coluna **Revisar?** e destacados em amarelo no Excel). "
                    "Você pode ajustá-los na tabela abaixo antes de baixar.",
                    icon=":material/info:",
                )

        # Gráfico e resumo por categoria
        with st.container(border=True):
            st.subheader(
                "Distribuição por categoria (minutos)",
                icon=":material/bar_chart:",
                anchor=False,
            )
            chart_col, table_col = st.columns([3, 2], vertical_alignment="top")
            with chart_col:
                _render_category_chart(final_summary)
            with table_col:
                st.dataframe(
                    final_summary,
                    hide_index=True,
                    column_config={
                        "categoria": st.column_config.TextColumn("Categoria"),
                        "minutos": st.column_config.NumberColumn("Minutos", format="%d"),
                        "percentual": st.column_config.NumberColumn(
                            "Part. (%)", format="percent"
                        ),
                        "blocos": st.column_config.NumberColumn("Blocos", format="%d"),
                        "pautas_distintas": st.column_config.NumberColumn(
                            "Pautas", format="%d"
                        ),
                    },
                    alt="Resumo consolidado de minutos, participação percentual, blocos e pautas por categoria",
                )

    with st.expander(
        "3. Visualizar base completa linha a linha (formato de exportação)",
        icon=":material/table_rows:",
        on_change="rerun",
    ) as rows_exp:
        if rows_exp.open:
            st.dataframe(
                final_rows,
                hide_index=True,
                column_config={
                    "bloco_id": st.column_config.NumberColumn("Bloco", format="#%d"),
                    "minutos_bloco": st.column_config.NumberColumn("Min bloco", format="%d"),
                    "confianca": st.column_config.NumberColumn("Confiança", format="%.2f"),
                    "revisao_humana": st.column_config.CheckboxColumn("Revisar?"),
                },
                alt="Base completa linha a linha com as colunas originais e classificações atribuídas",
            )

# Histórico de emissões/importações classificadas (inclui saídas do pipeline automático)
saved_files = _list_saved_outputs(limit=12)
if saved_files:
    with st.expander(
        f"Histórico de emissões/importações em {display_path(OUTPUT_SUBDIR)} ({len(saved_files)})",
        icon=":material/history:",
        on_change="rerun",
    ) as hist_exp:
        if hist_exp.open:
            for idx, path in enumerate(saved_files):
                mtime = datetime.fromtimestamp(path.stat().st_mtime).strftime(
                    "%d/%m/%Y %H:%M"
                )
                size_kb = max(1, path.stat().st_size // 1024)
                is_xlsx = path.suffix.lower() == ".xlsx"
                mime = (
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    if is_xlsx
                    else "text/csv"
                )
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.markdown(f"`{path.name}` · {size_kb} KB · {mtime}")
                    with st.container(
                        horizontal=True, horizontal_alignment="right", width="content"
                    ):
                        if is_xlsx:
                            if st.button(
                                "Abrir no painel",
                                icon=":material/open_in_new:",
                                type="secondary",
                                key=f"clf_hist_open_{idx}_{path.name}",
                            ):
                                try:
                                    _load_saved_workbook_into_state(path)
                                    st.rerun()
                                except Exception as exc:
                                    st.error(
                                        redact_secrets(str(exc)),
                                        title="Erro ao abrir histórico",
                                        icon=":material/error:",
                                    )
                        st.download_button(
                            "Baixar",
                            data=path.read_bytes(),
                            file_name=path.name,
                            mime=mime,
                            icon=":material/download:",
                            type="tertiary",
                            key=f"clf_hist_dl_{idx}_{path.name}",
                        )
