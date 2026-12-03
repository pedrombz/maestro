"""Página Visão geral do painel Maestro."""

from __future__ import annotations

from datetime import datetime, timedelta

import streamlit as st

from core import db, registry
from ui.helpers import (
    STATUS_META,
    format_duration,
    format_future,
    format_relative,
    format_trigger_config,
    hourly_status_df,
    load_next_runs,
    parse_iso,
    render_config_alerts,
    render_page_header,
    runs_column_config,
    runs_to_dataframe,
    show_run_dialog,
    status_badge_markdown,
)


@st.fragment(run_every=5)
def _render_live_overview() -> None:
    """Atualiza métricas, cartões, gráfico e últimas execuções a cada 5 s."""
    render_page_header(
        "Visão geral",
        "Acompanhe em tempo real o status dos pipelines, os resultados das últimas 24 horas e as próximas execuções.",
    )

    running_count = db.count_running()
    runs_24h = db.get_runs_since(hours=24)
    total_24h = len(runs_24h)
    success_24h = sum(1 for r in runs_24h if r["status"] == "success")
    failures_24h = sum(1 for r in runs_24h if r["status"] in ("failed", "timeout"))
    finished_24h = sum(
        1 for r in runs_24h if r["status"] in ("success", "failed", "timeout")
    )
    success_rate = (
        f"{(success_24h / finished_24h) * 100:.0f}%" if finished_24h > 0 else "—"
    )

    hourly_df = hourly_status_df(runs_24h)

    next_runs = load_next_runs()
    future_next: list[tuple[datetime, str]] = []
    now = datetime.now()
    for pname, iso_str in next_runs.items():
        dt = parse_iso(iso_str)
        if dt is not None and dt >= now - timedelta(seconds=5):
            future_next.append((dt, pname))
    future_next.sort(key=lambda item: item[0])

    if future_next:
        next_dt, next_pipeline = future_next[0]
        next_display = next_dt.strftime("%H:%M:%S")
        next_desc = f"{next_pipeline} ({format_future(next_dt)})"
    else:
        next_display = "—"
        next_desc = "Nenhum agendamento previsto"

    with st.grid(4, min_column_width=175, gap="small"):
        st.metric(
            "Execuções (24h)",
            total_24h,
            delta_description=(
                f"{running_count} em execução agora"
                if running_count
                else "nenhuma em execução"
            ),
            icon=":material/bolt:",
            border=True,
            height="stretch",
            help="Total de execuções iniciadas nas últimas 24 horas.",
        )
        st.metric(
            "Taxa de sucesso",
            success_rate,
            delta_description=(
                f"{success_24h} de {finished_24h} finalizadas"
                if finished_24h > 0
                else "sem execuções finalizadas"
            ),
            icon=":material/verified:",
            border=True,
            height="stretch",
            help="Proporção de execuções concluídas sem erro nas últimas 24 horas.",
        )
        st.metric(
            "Falhas (24h)",
            failures_24h,
            delta_description="erros ou tempo esgotado",
            icon=":material/error_outline:",
            border=True,
            height="stretch",
            help="Execuções que falharam ou excederam o tempo limite nas últimas 24h.",
        )
        st.metric(
            "Próxima execução",
            next_display,
            delta_description=next_desc,
            icon=":material/schedule:",
            border=True,
            height="stretch",
            help="Horário do próximo disparo automático agendado.",
        )

    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader("Pipelines", icon=":material/account_tree:", anchor=False)
        with st.container(horizontal=True, horizontal_alignment="right", width="content"):
            st.page_link(
                "app_pages/pipelines.py",
                label="Gerenciar pipelines",
                icon=":material/arrow_forward:",
            )

    pipelines, config_errors = registry.load_pipelines_with_errors()
    render_config_alerts(config_errors, pipelines)
    recent_map = db.last_runs(limit=12)

    if not pipelines:
        st.info(
            "Nenhum pipeline encontrado na pasta `pipelines/`. Consulte o guia no README para criar o primeiro fluxo.",
            icon=":material/info:",
        )
    else:
        grid_cols = min(3, max(1, len(pipelines)))
        with st.grid(grid_cols, min_column_width=300, gap="medium"):
            for cfg in pipelines:
                name = cfg["name"]
                enabled = db.is_enabled(name, default=bool(cfg.get("enabled", True)))
                history = recent_map.get(name, []) if isinstance(recent_map, dict) else []
                latest = history[0] if history else None

                with st.container(border=True, height="stretch"):
                    with st.container(horizontal=True, vertical_alignment="center"):
                        st.markdown(f"**{name}**")
                        with st.container(
                            horizontal=True,
                            horizontal_alignment="right",
                            width="content",
                        ):
                            if enabled:
                                st.markdown(":green-badge[:material/check: Ativo]")
                            else:
                                st.markdown(":gray-badge[:material/pause: Pausado]")

                    if cfg.get("description"):
                        st.caption(cfg["description"])

                    if latest is not None:
                        started_dt = parse_iso(latest["started_at"])
                        rel = format_relative(started_dt)
                        dur = format_duration(latest["duration"])
                        st.markdown(
                            f"{status_badge_markdown(latest['status'])} · {rel} · {dur}"
                        )
                    else:
                        st.markdown(
                            ":gray-badge[:material/radio_button_unchecked: Nunca executado]"
                        )

                    next_iso = next_runs.get(name)
                    if enabled and next_iso:
                        next_dt = parse_iso(next_iso)
                        next_fmt = (
                            f"{next_dt.strftime('%d/%m %H:%M:%S')} ({format_future(next_dt)})"
                            if next_dt
                            else next_iso
                        )
                        st.caption(f":material/schedule: Próxima execução: {next_fmt}")
                    else:
                        st.caption(
                            f":material/bolt: {format_trigger_config(cfg.get('trigger', {}))}"
                        )

                    if history:
                        recent_slice = history[:8]
                        ok_recent = sum(
                            1 for r in recent_slice if r["status"] == "success"
                        )
                        icons = " ".join(
                            STATUS_META.get(r["status"], {}).get(
                                "md_icon", ":gray[:material/help:]"
                            )
                            for r in reversed(recent_slice)
                        )
                        st.caption(
                            f"Recentes ({ok_recent}/{len(recent_slice)} OK): {icons}"
                        )
                    else:
                        st.caption("Sem histórico de execuções ainda.")

                    st.space("stretch")

                    with st.container(horizontal=True, vertical_alignment="center"):
                        if st.button(
                            "Executar agora",
                            icon=":material/play_arrow:",
                            key=f"overview_run_{name}",
                            type="secondary",
                            width="stretch",
                        ):
                            cmd_id = db.add_command(name)
                            st.toast(
                                f"Execução #{cmd_id} enfileirada para '{name}'.",
                                icon=":material/play_arrow:",
                            )
                        if latest is not None and st.button(
                            "Log",
                            icon=":material/article:",
                            key=f"overview_log_{name}",
                            type="tertiary",
                            help="Abrir o último log deste pipeline",
                        ):
                            show_run_dialog(dict(latest))

    with st.container(border=True):
        with st.container(gap="xxsmall"):
            st.subheader(
                "Execuções nas últimas 24 horas",
                icon=":material/bar_chart:",
                anchor=False,
            )
            st.caption("Distribuição por hora e resultado final de cada execução.")

        if total_24h == 0:
            st.caption("Nenhuma execução registrada nas últimas 24 horas.")
        else:
            st.echarts_chart(
                {
                    "tooltip": {
                        "trigger": "axis",
                        "axisPointer": {"type": "shadow"},
                    },
                    "legend": {"top": 0},
                    "grid": {"left": 32, "right": 12, "top": 36, "bottom": 24},
                    "dataset": {"source": hourly_df},
                    "xAxis": {
                        "type": "category",
                        "axisLine": {"lineStyle": {"opacity": 0.25}},
                    },
                    "yAxis": {
                        "type": "value",
                        "minInterval": 1,
                        "splitLine": {
                            "lineStyle": {"type": "dashed", "opacity": 0.18}
                        },
                    },
                    "series": [
                        {
                            "type": "bar",
                            "name": "Sucesso",
                            "stack": "total",
                            "barMaxWidth": 22,
                            "itemStyle": {
                                "color": "#10B981",
                                "borderRadius": [3, 3, 0, 0],
                            },
                            "encode": {"x": "Hora", "y": "Sucesso"},
                        },
                        {
                            "type": "bar",
                            "name": "Falha",
                            "stack": "total",
                            "barMaxWidth": 22,
                            "itemStyle": {
                                "color": "#F43F5E",
                                "borderRadius": [3, 3, 0, 0],
                            },
                            "encode": {"x": "Hora", "y": "Falha"},
                        },
                        {
                            "type": "bar",
                            "name": "Tempo esgotado",
                            "stack": "total",
                            "barMaxWidth": 22,
                            "itemStyle": {
                                "color": "#FBBF24",
                                "borderRadius": [3, 3, 0, 0],
                            },
                            "encode": {"x": "Hora", "y": "Tempo esgotado"},
                        },
                        {
                            "type": "bar",
                            "name": "Em execução",
                            "stack": "total",
                            "barMaxWidth": 22,
                            "itemStyle": {
                                "color": "#22D3EE",
                                "borderRadius": [3, 3, 0, 0],
                            },
                            "encode": {"x": "Hora", "y": "Em execução"},
                        },
                    ],
                },
                height=240,
                key="overview_hourly_chart",
                alt=(
                    f"Execuções por hora nas últimas 24 horas: {total_24h} no total, "
                    f"{success_24h} com sucesso e {failures_24h} falhas."
                ),
            )

    with st.container(border=True):
        with st.container(horizontal=True, vertical_alignment="center"):
            with st.container(gap="xxsmall"):
                st.subheader(
                    "Últimas 10 execuções",
                    icon=":material/history:",
                    anchor=False,
                )
                st.caption(
                    "Clique em 'Ver log' em qualquer linha para abrir os detalhes e a saída completa."
                )
            with st.container(
                horizontal=True, horizontal_alignment="right", width="content"
            ):
                st.page_link(
                    "app_pages/execucoes_logs.py",
                    label="Ver histórico completo",
                    icon=":material/arrow_forward:",
                )

        latest_10 = db.get_runs(limit=10)
        if not latest_10:
            st.info(
                "Ainda não há execuções registradas.",
                icon=":material/info:",
            )
        else:
            st.dataframe(
                runs_to_dataframe(latest_10, include_action=True, compact=True),
                hide_index=True,
                column_config=runs_column_config(
                    include_action=True,
                    action_key="overview_run_action",
                ),
                alt="Tabela com as 10 execuções mais recentes de pipelines",
            )
            click = st.session_state.get("overview_run_action")
            if click is not None and 0 <= click.row < len(latest_10):
                show_run_dialog(dict(latest_10[click.row]))


_render_live_overview()
