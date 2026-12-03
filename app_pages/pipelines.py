"""Página Pipelines: gerenciamento, ativação, execução manual e envio de arquivos."""

from __future__ import annotations

import streamlit as st

import config
from core import db, registry
from ui.helpers import (
    display_path,
    format_duration,
    format_future,
    format_relative,
    format_trigger_config,
    load_next_runs,
    parse_iso,
    render_config_alerts,
    render_page_header,
    save_uploaded_file,
    show_run_dialog,
    status_badge_markdown,
    upload_signature,
)

render_page_header(
    "Pipelines",
    "Ative ou pause agendamentos, dispare execuções manuais e envie arquivos para processamento.",
)

pipelines, config_errors = registry.load_pipelines_with_errors()
render_config_alerts(config_errors, pipelines)
if not pipelines:
    st.info(
        "Nenhum pipeline cadastrado na pasta `pipelines/`. Crie uma subpasta com `config.yaml` e `pipeline.py` para começar.",
        icon=":material/info:",
    )
    st.stop()

with st.container(horizontal=True, vertical_alignment="center"):
    search_query = st.text_input(
        "Buscar pipeline",
        placeholder="Filtrar por nome ou descrição...",
        label_visibility="collapsed",
        icon=":material/search:",
        type="search",
        live="200ms",
        key="pipelines_search",
    )
    state_filter = st.segmented_control(
        "Filtrar por estado",
        ["Todos", "Ativos", "Pausados"],
        default="Todos",
        required=True,
        label_visibility="collapsed",
        key="pipelines_state_filter",
    )
    if st.button(
        "Atualizar",
        icon=":material/refresh:",
        type="secondary",
        key="pipelines_refresh_btn",
        help="Atualiza os status e últimas execuções dos pipelines.",
    ):
        st.rerun()

next_runs = load_next_runs()
recent_map = db.last_runs(limit=1)

filtered = []
q = (search_query or "").strip().lower()
for cfg in pipelines:
    name = cfg["name"]
    enabled = db.is_enabled(name, default=bool(cfg.get("enabled", True)))
    if state_filter == "Ativos" and not enabled:
        continue
    if state_filter == "Pausados" and enabled:
        continue
    if q:
        desc = str(cfg.get("description", "")).lower()
        if q not in name.lower() and q not in desc:
            continue
    filtered.append((cfg, enabled))

if not filtered:
    st.info(
        "Nenhum pipeline corresponde aos filtros selecionados.",
        icon=":material/filter_list_off:",
    )

    def _reset_pipeline_filters() -> None:
        st.session_state["pipelines_search"] = ""
        st.session_state["pipelines_state_filter"] = "Todos"

    st.button(
        "Limpar filtros",
        icon=":material/restart_alt:",
        key="pipelines_clear_filters",
        on_click=_reset_pipeline_filters,
    )
    st.stop()

st.caption(f"Exibindo {len(filtered)} de {len(pipelines)} pipeline(s) cadastrado(s).")

with st.grid(2, min_column_width=380, gap="medium"):
    for cfg, enabled in filtered:
        name = cfg["name"]
        trig = cfg.get("trigger", {})
        trig_type = str(trig.get("type", "manual")).lower()
        trig_desc = format_trigger_config(trig)

        history = recent_map.get(name, []) if isinstance(recent_map, dict) else []
        latest = history[0] if history else None

        with st.container(border=True, height="stretch"):
            with st.container(horizontal=True, vertical_alignment="center"):
                with st.container(gap="xxsmall"):
                    st.subheader(name, anchor=False)
                with st.container(
                    horizontal=True,
                    horizontal_alignment="right",
                    vertical_alignment="center",
                    width="content",
                ):
                    if enabled:
                        st.markdown(":green-badge[:material/check: Ativo]")
                    else:
                        st.markdown(":gray-badge[:material/pause: Pausado]")

                    toggle_key = f"toggle_enabled_{name}"

                    def _on_toggle(
                        pipeline_name: str = name, key: str = toggle_key
                    ) -> None:
                        new_state = bool(st.session_state[key])
                        db.set_enabled(pipeline_name, new_state)
                        st.toast(
                            f"Pipeline '{pipeline_name}' {'ativado' if new_state else 'pausado'}.",
                            icon=":material/check_circle:"
                            if new_state
                            else ":material/pause_circle:",
                        )

                    st.toggle(
                        "Ativo",
                        value=enabled,
                        key=toggle_key,
                        on_change=_on_toggle,
                        label_visibility="collapsed",
                        help="Ativa ou pausa os disparos automáticos deste pipeline.",
                    )

            if cfg.get("description"):
                st.caption(cfg["description"])
            else:
                st.caption("Sem descrição cadastrada.")

            retries_text = (
                f"{cfg['retries']} extra(s) · espera {cfg['retry_delay']}s"
                if cfg["retries"] > 0
                else "Sem retentativas"
            )

            col_a, col_b = st.columns(2)
            with col_a:
                st.caption(":material/bolt: Gatilho")
                st.markdown(trig_desc)
                st.caption(":material/timer: Limite e retentativas")
                st.markdown(f"{cfg['timeout']}s · {retries_text}")

            with col_b:
                st.caption(":material/history: Última execução")
                if latest is not None:
                    started_dt = parse_iso(latest["started_at"])
                    st.markdown(
                        f"{status_badge_markdown(latest['status'])} · "
                        f"{format_relative(started_dt)} ({format_duration(latest['duration'])})"
                    )
                else:
                    st.markdown("Nunca executado")

                if enabled and name in next_runs:
                    next_dt = parse_iso(next_runs[name])
                    if next_dt:
                        st.caption(":material/schedule: Próxima execução")
                        st.markdown(
                            f"{next_dt.strftime('%d/%m %H:%M:%S')} ({format_future(next_dt)})"
                        )
                elif trig_type == "file":
                    inbox_path = config.INBOX_DIR / name
                    st.caption(":material/folder_open: Pasta monitorada")
                    st.markdown(f"`{display_path(inbox_path)}`")

            st.space("stretch")

            with st.container(horizontal=True, vertical_alignment="center"):
                if st.button(
                    "Executar agora",
                    icon=":material/play_arrow:",
                    type="primary" if enabled else "secondary",
                    key=f"run_now_{name}",
                ):
                    cmd_id = db.add_command(name)
                    st.toast(
                        f"Comando #{cmd_id} enviado para '{name}'.",
                        icon=":material/play_arrow:",
                    )

                with st.popover(
                    "Enviar arquivo",
                    icon=":material/upload_file:",
                ):
                    st.markdown(f"**Enviar arquivo para `{name}`**")
                    if trig_type == "file":
                        st.caption(
                            "O arquivo será salvo na pasta monitorada e processado automaticamente pelo motor."
                        )
                    else:
                        st.caption(
                            "O arquivo será salvo na pasta de entrada e uma execução manual será iniciada imediatamente."
                        )

                    uploaded = st.file_uploader(
                        f"Selecionar arquivo para {name}",
                        key=f"uploader_{name}",
                    )
                    if uploaded is not None:
                        upload_sig = upload_signature(uploaded)
                        state_key = f"last_upload_{name}"
                        if st.session_state.get(state_key) != upload_sig:
                            dest_path, cmd_id = save_uploaded_file(
                                name, uploaded, trig_type
                            )
                            st.session_state[state_key] = upload_sig
                            if cmd_id is not None:
                                st.success(
                                    f"Arquivo salvo (`{dest_path.name}`) e execução #{cmd_id} enfileirada.",
                                    icon=":material/check_circle:",
                                )
                            else:
                                st.success(
                                    f"Arquivo salvo (`{dest_path.name}`). O monitor de pastas iniciará a execução automaticamente.",
                                    icon=":material/check_circle:",
                                )

                if latest is not None:
                    if st.button(
                        "Último log",
                        icon=":material/article:",
                        type="tertiary",
                        key=f"last_log_{name}",
                    ):
                        show_run_dialog(dict(latest))
