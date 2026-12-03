"""Página Execuções e logs: histórico detalhado, filtros e leitor de logs."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

from core import db, registry
from ui.helpers import (
    LABEL_TO_STATUS,
    STATUS_OPTIONS_PT,
    format_datetime_br,
    format_duration,
    format_trigger_run,
    render_log_viewer,
    render_page_header,
    runs_column_config,
    runs_to_dataframe,
    status_badge_markdown,
)

render_page_header(
    "Execuções e logs",
    "Consulte o histórico completo, filtre por pipeline ou resultado e inspecione os registros de execução.",
)

pipelines = registry.load_pipelines()
pipeline_names = ["Todos"] + [p["name"] for p in pipelines]

with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="bottom"):
        selected_pipeline = st.selectbox(
            "Pipeline",
            pipeline_names,
            key="logs_filter_pipeline",
        )
        selected_status_labels = st.pills(
            "Resultado",
            STATUS_OPTIONS_PT,
            selection_mode="multi",
            key="logs_filter_status",
            help="Selecione um ou mais resultados para filtrar. Sem seleção exibe todos.",
        )
        selected_limit = st.segmented_control(
            "Limite",
            [50, 100, 200],
            default=100,
            required=True,
            key="logs_filter_limit",
        )
        if st.button(
            "Atualizar",
            icon=":material/refresh:",
            type="secondary",
            key="logs_refresh_btn",
        ):
            st.rerun()

raw_runs = db.get_runs(
    limit=int(selected_limit or 100),
    pipeline=None if selected_pipeline == "Todos" else selected_pipeline,
)

if selected_status_labels:
    allowed_statuses = {
        LABEL_TO_STATUS[lbl]
        for lbl in selected_status_labels
        if lbl in LABEL_TO_STATUS
    }
    runs = [r for r in raw_runs if r["status"] in allowed_statuses]
else:
    runs = raw_runs

if not runs:
    st.info(
        "Nenhuma execução encontrada para os filtros selecionados.",
        icon=":material/search_off:",
    )
    def _reset_log_filters() -> None:
        st.session_state["logs_filter_pipeline"] = "Todos"
        st.session_state["logs_filter_status"] = []
        st.session_state["logs_filter_limit"] = 100

    st.button(
        "Limpar filtros",
        icon=":material/restart_alt:",
        key="logs_clear_filters",
        on_click=_reset_log_filters,
    )
    st.stop()

ok_count = sum(1 for r in runs if r["status"] == "success")
err_count = sum(1 for r in runs if r["status"] in ("failed", "timeout"))
st.caption(
    f"Exibindo **{len(runs)}** execução(ões) · {ok_count} com sucesso · {err_count} com falha ou tempo esgotado. "
    "Clique em qualquer linha da tabela para visualizar o log correspondente."
)

has_files = any(r["input_file"] for r in runs)
has_errors = any(r["error"] for r in runs)

table_event = st.dataframe(
    runs_to_dataframe(runs, include_file=has_files, include_error=has_errors),
    hide_index=True,
    on_select="rerun",
    selection_mode="single-row",
    key="logs_runs_table",
    column_config=runs_column_config(),
    height=320,
    alt="Histórico de execuções filtradas com seleção de linha para inspeção de log",
)

selected_rows = table_event.selection.rows if table_event else []
selected_idx = selected_rows[0] if selected_rows else 0
if selected_idx >= len(runs):
    selected_idx = 0
selected_run = runs[selected_idx]
run_id = int(selected_run["id"])

with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        with st.container(gap=None):
            st.subheader(
                f"Execução #{run_id} · {selected_run['pipeline']}",
                icon=":material/terminal:",
                anchor=False,
            )
            st.caption(
                "Exibindo a execução selecionada na tabela acima (por padrão, a mais recente)."
            )
        with st.container(
            horizontal=True,
            horizontal_alignment="right",
            vertical_alignment="center",
            width="content",
        ):
            st.markdown(status_badge_markdown(selected_run["status"]))

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(
        "Origem",
        format_trigger_run(selected_run["trigger"]),
        border=True,
        height="stretch",
    )
    m2.metric(
        "Início",
        format_datetime_br(selected_run["started_at"]),
        border=True,
        height="stretch",
    )
    m3.metric(
        "Duração",
        format_duration(selected_run["duration"]),
        border=True,
        height="stretch",
    )
    m4.metric(
        "Tentativas",
        str(selected_run["attempts"]),
        border=True,
        height="stretch",
    )

    if selected_run["input_file"]:
        st.caption(
            f":material/description: Arquivo de entrada: `{Path(selected_run['input_file']).name}`"
        )

    render_log_viewer(dict(selected_run), key_prefix="logs_page", code_height=380)
