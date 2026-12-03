"""Utilitários de formatação em português, leitura de estado e diálogo de logs."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

import config
from core import db

ASSETS_DIR = config.BASE_DIR / "assets"
LOGO_PATH = ASSETS_DIR / "jangadeiro_logo.png"
ICON_PATH = ASSETS_DIR / "jangadeiro_icon.png"

BRAND_COLORS = {
    "purple": "#9149F7",
    "gold": "#FFBE00",
    "crimson": "#E62C59",
    "cyan": "#00CADF",
    "emerald": "#10B981",
}

STATUS_META: dict[str, dict[str, str]] = {
    "success": {
        "label": "Sucesso",
        "badge": ":green-badge[:material/check_circle: Sucesso]",
        "icon": ":material/check_circle:",
        "md_icon": ":green[:material/check_circle:]",
        "color": "#10B981",
    },
    "failed": {
        "label": "Falha",
        "badge": ":red-badge[:material/error: Falha]",
        "icon": ":material/error:",
        "md_icon": ":red[:material/error:]",
        "color": "#E62C59",
    },
    "timeout": {
        "label": "Tempo esgotado",
        "badge": ":orange-badge[:material/timer_off: Tempo esgotado]",
        "icon": ":material/timer_off:",
        "md_icon": ":orange[:material/timer_off:]",
        "color": "#FFBE00",
    },
    "running": {
        "label": "Em execução",
        "badge": ":blue-badge[:material/sync: Em execução]",
        "icon": ":material/sync:",
        "md_icon": ":blue[:material/sync:]",
        "color": "#00CADF",
    },
}

STATUS_OPTIONS_PT: list[str] = ["Sucesso", "Falha", "Tempo esgotado", "Em execução"]
STATUS_COLORS_HEX: list[str] = ["#10B981", "#E62C59", "#FFBE00", "#00CADF"]
LABEL_TO_STATUS: dict[str, str] = {
    meta["label"]: key for key, meta in STATUS_META.items()
}

TRIGGER_TYPE_LABELS: dict[str, str] = {
    "interval": "Periódico",
    "cron": "Cron",
    "fixed": "Horário fixo",
    "file": "Pasta monitorada",
    "after": "Encadeado",
    "manual": "Manual",
}


def parse_iso(value: str | None) -> datetime | None:
    """Converte string ISO 8601 para datetime local naive."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def format_datetime_br(value: str | datetime | None) -> str:
    """Formata data/hora no padrão brasileiro (DD/MM/AAAA HH:MM:SS)."""
    dt = parse_iso(value) if isinstance(value, str) else value
    if dt is None:
        return "—"
    return dt.strftime("%d/%m/%Y %H:%M:%S")


def format_relative(dt: datetime | None) -> str:
    """Formata tempo decorrido passado em português."""
    if dt is None:
        return "nunca executado"
    delta = max(0, int((datetime.now() - dt).total_seconds()))
    if delta < 5:
        return "agora mesmo"
    if delta < 60:
        return f"há {delta}s"
    if delta < 3600:
        return f"há {delta // 60} min"
    if delta < 86400:
        return f"há {delta // 3600}h"
    return f"há {delta // 86400}d"


def format_future(dt: datetime | None) -> str:
    """Formata tempo restante até uma execução futura em português."""
    if dt is None:
        return "—"
    delta = int((dt - datetime.now()).total_seconds())
    if delta <= 0:
        return "a qualquer momento"
    if delta < 60:
        return f"em {delta}s"
    if delta < 3600:
        return f"em {delta // 60} min"
    if delta < 86400:
        return f"em {delta // 3600}h {(delta % 3600) // 60}min"
    return f"em {delta // 86400}d"


def format_duration(seconds: float | None) -> str:
    """Formata duração em segundos de forma legível em português."""
    if seconds is None:
        return "—"
    if seconds < 60:
        return f"{seconds:.1f}s".replace(".", ",")
    minutes = int(seconds // 60)
    rem = int(round(seconds % 60))
    if minutes < 60:
        return f"{minutes}m {rem:02d}s"
    hours = minutes // 60
    rem_min = minutes % 60
    return f"{hours}h {rem_min:02d}m"


def format_trigger_config(trigger: dict[str, Any]) -> str:
    """Descreve o gatilho configurado no YAML em português simples."""
    ttype = str(trigger.get("type", "manual")).lower()
    if ttype == "interval":
        parts = []
        if trigger.get("hours"):
            parts.append(f"{trigger['hours']}h")
        if trigger.get("minutes"):
            parts.append(f"{trigger['minutes']} min")
        if trigger.get("seconds"):
            parts.append(f"{trigger['seconds']}s")
        return "A cada " + (" ".join(parts) if parts else "1 min")
    if ttype == "cron":
        return f"Agendamento Cron ({trigger.get('expression', '—')})"
    if ttype == "fixed":
        times = ", ".join(str(t) for t in (trigger.get("times") or []))
        return f"Horário fixo ({times or '—'})"
    if ttype == "file":
        pattern = trigger.get("pattern", "*.*")
        return f"Arquivo novo (`{pattern}`)"
    if ttype == "after":
        return f"Após concluir: {trigger.get('pipeline', '—')}"
    return "Apenas manual"


def format_trigger_run(trigger_str: str | None) -> str:
    """Traduz o valor da coluna trigger de uma execução para português."""
    if not trigger_str:
        return "Desconhecido"
    lower = trigger_str.lower()
    if lower == "interval":
        return "Agendamento periódico"
    if lower == "cron":
        return "Agendamento Cron"
    if lower == "fixed":
        return "Horário fixo"
    if lower == "file":
        return "Arquivo recebido"
    if lower == "manual":
        return "Execução manual"
    if lower.startswith("after:"):
        upstream = trigger_str.split(":", 1)[1]
        return f"Após: {upstream}"
    return trigger_str


def status_label(status: str) -> str:
    """Retorna o rótulo em português para um status."""
    meta = STATUS_META.get(status)
    return meta["label"] if meta else status


def status_badge_markdown(status: str) -> str:
    """Retorna badge colorido em Markdown com ícone Material."""
    meta = STATUS_META.get(status)
    return meta["badge"] if meta else status


def load_next_runs() -> dict[str, str]:
    """Lê o mapa de próximos disparos gravado pelo motor no banco kv."""
    raw = db.get_state("next_runs", "{}")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def is_engine_online() -> tuple[bool, int | None]:
    """Verifica se o sinal de vida do motor foi atualizado nos últimos 15 s."""
    hb = parse_iso(db.get_state("heartbeat"))
    if hb is None:
        return False, None
    age = int((datetime.now() - hb).total_seconds())
    return age < 15, max(0, age)


def inject_brand_styles() -> None:
    """Injeta CSS leve para fluidez visual e identidade Jangadeiro."""
    st.html(
        """
        <style>
            /* Barra cromática sutil no topo inspirada na identidade Jangadeiro */
            .stApp::before {
                content: "";
                position: fixed;
                top: 0;
                left: 0;
                right: 0;
                height: 3px;
                background: linear-gradient(90deg, #00CADF 0%, #9149F7 36%, #E62C59 72%, #FFBE00 100%);
                z-index: 999999;
                pointer-events: none;
            }

            /* Transições fluidas em cartões, métricas e botões */
            [data-testid="stVerticalBlockBorderWrapper"],
            [data-testid="stMetric"],
            .stButton > button,
            .stDownloadButton > button {
                transition: transform 0.16s ease, border-color 0.18s ease, box-shadow 0.18s ease;
            }

            [data-testid="stVerticalBlockBorderWrapper"]:hover,
            [data-testid="stMetric"]:hover {
                border-color: rgba(145, 73, 247, 0.45) !important;
                box-shadow: 0 6px 20px -8px rgba(145, 73, 247, 0.22);
            }

            .stButton > button:hover,
            .stDownloadButton > button:hover {
                transform: translateY(-1px);
            }

            /* Faixa decorativa sutil sob o cabeçalho da página */
            .maestro-header-accent {
                height: 2px;
                width: 84px;
                border-radius: 999px;
                margin-top: 0.45rem;
                margin-bottom: 0.35rem;
                background: linear-gradient(90deg, #9149F7 0%, #00CADF 55%, #FFBE00 100%);
            }

            /* Logo na barra superior com respiro limpo */
            [data-testid="stLogo"] {
                height: 1.9rem !important;
                width: auto !important;
            }

            @media (prefers-reduced-motion: reduce) {
                [data-testid="stVerticalBlockBorderWrapper"],
                [data-testid="stMetric"],
                .stButton > button,
                .stDownloadButton > button {
                    transition: none !important;
                    transform: none !important;
                }
            }
        </style>
        """
    )


def render_page_header(
    title: str,
    subtitle: str,
    *,
    show_status: bool = True,
) -> tuple[bool, int | None]:
    """Desenha cabeçalho padronizado da página com status do motor à direita."""
    online, hb_age = is_engine_online()
    running_count = db.count_running()

    with st.container(horizontal=True, vertical_alignment="center"):
        with st.container(gap=None):
            st.caption(":violet[**MAESTRO · JANGADEIRO**]")
            st.title(title, anchor=False)
            st.caption(subtitle)
            st.html('<div class="maestro-header-accent"></div>')

        if show_status:
            with st.container(
                horizontal=True,
                horizontal_alignment="right",
                vertical_alignment="center",
                width="content",
            ):
                if online:
                    if running_count > 0:
                        st.markdown(
                            f":blue-badge[:material/sync: {running_count} em execução]"
                        )
                    st.markdown(
                        f":green-badge[:material/sensors: Motor ativo · há {hb_age}s]"
                    )
                else:
                    st.markdown(
                        ":red-badge[:material/cloud_off: Motor offline]"
                    )

    if show_status and not online:
        detail = (
            f"Último sinal recebido há {hb_age}s."
            if hb_age is not None
            else "Nenhum sinal registrado até o momento."
        )
        st.error(
            f"O serviço em segundo plano não está respondendo ({detail}). "
            "Os agendamentos automáticos e execuções manuais ficarão aguardando até que "
            "ele seja iniciado com `python engine.py` (ou pelo `run.bat`).",
            title="Motor de execução offline",
            icon=":material/cloud_off:",
        )

    return online, hb_age


def hourly_status_df(runs_24h: list[Any]) -> pd.DataFrame:
    """Monta tabela de execuções por hora (últimas 24h) com colunas em português."""
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    hours = [now - timedelta(hours=offset) for offset in range(23, -1, -1)]
    buckets: dict[str, dict[str, int]] = {
        h.strftime("%H:%M"): {
            "Sucesso": 0,
            "Falha": 0,
            "Tempo esgotado": 0,
            "Em execução": 0,
        }
        for h in hours
    }
    hour_keys = {h.replace(minute=0, second=0, microsecond=0): h.strftime("%H:%M") for h in hours}

    for row in runs_24h:
        dt = parse_iso(row["started_at"])
        if dt is None:
            continue
        bucket_dt = dt.replace(minute=0, second=0, microsecond=0)
        key = hour_keys.get(bucket_dt)
        if key is None:
            continue
        label = status_label(row["status"])
        if label in buckets[key]:
            buckets[key][label] += 1

    records = [{"Hora": hora, **counts} for hora, counts in buckets.items()]
    return pd.DataFrame(records)


def runs_to_dataframe(rows: list[Any], *, include_action: bool = False) -> pd.DataFrame:
    """Converte linhas da tabela runs em DataFrame pronto para exibição."""
    columns = [
        "ID",
        "Pipeline",
        "Resultado",
        "Origem",
        "Início",
        "Duração",
        "Tentativas",
        "Arquivo",
        "Erro",
    ]
    if include_action:
        columns.append("Log")

    if not rows:
        empty = pd.DataFrame(columns=columns)
        empty["Início"] = pd.to_datetime(empty["Início"])
        return empty

    records: list[dict[str, Any]] = []
    for r in rows:
        item: dict[str, Any] = {
            "ID": int(r["id"]),
            "Pipeline": r["pipeline"],
            "Resultado": [status_label(r["status"])],
            "Origem": format_trigger_run(r["trigger"]),
            "Início": parse_iso(r["started_at"]),
            "Duração": format_duration(r["duration"]),
            "Tentativas": int(r["attempts"]),
            "Arquivo": Path(r["input_file"]).name if r["input_file"] else "—",
            "Erro": r["error"] or "—",
        }
        if include_action:
            item["Log"] = ":material/article: Ver log"
        records.append(item)
    return pd.DataFrame(records)


def runs_column_config(*, include_action: bool = False, action_key: str | None = None, on_action: Any = None) -> dict[str, Any]:
    """Retorna configuração padronizada de colunas para tabelas de execuções."""
    cfg: dict[str, Any] = {
        "ID": st.column_config.NumberColumn("ID", format="#%d", width="small"),
        "Pipeline": st.column_config.TextColumn("Pipeline"),
        "Resultado": st.column_config.MultiselectColumn(
            "Resultado",
            options=STATUS_OPTIONS_PT,
            color=STATUS_COLORS_HEX,
        ),
        "Origem": st.column_config.TextColumn("Origem"),
        "Início": st.column_config.DatetimeColumn(
            "Início",
            format="DD/MM/YYYY HH:mm:ss",
        ),
        "Duração": st.column_config.TextColumn("Duração", width="small"),
        "Tentativas": st.column_config.NumberColumn(
            "Tentativas", format="%d", width="small"
        ),
        "Arquivo": st.column_config.TextColumn("Arquivo"),
        "Erro": st.column_config.TextColumn("Resumo do erro", width="medium"),
    }
    if include_action and action_key:
        cfg["Log"] = st.column_config.ButtonColumn(
            "Log",
            type="tertiary",
            key=action_key,
            on_click=on_action,
            width="small",
        )
    return cfg


def render_config_alerts(
    config_errors: list[dict[str, str]],
    pipelines: list[dict[str, Any]],
) -> None:
    """Exibe avisos para pipelines com erro de leitura ou configuração inválida."""
    for err in config_errors:
        st.warning(
            f"Pipeline `{err['pipeline']}` ignorado: {err['error']}",
            title="Erro de configuração YAML",
            icon=":material/warning:",
        )
    for cfg in pipelines:
        for warning_msg in cfg.get("warnings") or []:
            st.warning(
                f"Pipeline `{cfg['name']}`: {warning_msg}",
                title="Aviso de agendamento",
                icon=":material/warning:",
            )


def read_run_log(run_id: int) -> tuple[bool, str, Path]:
    """Lê o arquivo de log de uma execução."""
    log_path = config.LOGS_DIR / f"run_{run_id}.log"
    if not log_path.is_file():
        return False, "", log_path
    content = log_path.read_text(encoding="utf-8", errors="replace")
    return True, content, log_path


def render_log_viewer(
    run_data: dict[str, Any],
    *,
    key_prefix: str,
    code_height: int = 380,
) -> None:
    """Renderiza alerta de erro, barra de ações (download/reexecução) e conteúdo do log."""
    run_id = int(run_data["id"])
    pipeline_name = str(run_data["pipeline"])

    if run_data.get("error"):
        st.error(
            str(run_data["error"]),
            title="Erro registrado",
            icon=":material/error:",
        )

    found, content, log_path = read_run_log(run_id)
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown("**Registro de log**")
        with st.container(
            horizontal=True,
            horizontal_alignment="right",
            vertical_alignment="center",
            width="content",
        ):
            if st.button(
                "Reexecutar",
                icon=":material/replay:",
                type="secondary",
                key=f"{key_prefix}_rerun_{run_id}",
            ):
                cmd_id = db.add_command(pipeline_name)
                st.toast(
                    f"Nova execução #{cmd_id} enfileirada para '{pipeline_name}'.",
                    icon=":material/play_arrow:",
                )
            if found:
                st.download_button(
                    "Baixar log",
                    data=content or "(log vazio)",
                    file_name=log_path.name,
                    mime="text/plain",
                    icon=":material/download:",
                    type="secondary",
                    key=f"{key_prefix}_dl_{run_id}",
                )

    if found:
        st.code(
            content or "(arquivo de log vazio)",
            language="log",
            line_numbers=True,
            wrap_lines=True,
            height=code_height,
        )
    else:
        st.warning(
            f"Arquivo de log não encontrado em `{log_path}`.",
            icon=":material/warning:",
        )


@st.dialog("Detalhes da execução", position="right", width="medium")
def show_run_dialog(run_data: dict[str, Any]) -> None:
    """Abre painel lateral com metadados e log completo da execução."""
    run_id = int(run_data["id"])
    status = str(run_data["status"])

    with st.container(horizontal=True, vertical_alignment="center"):
        st.subheader(f"Execução #{run_id} · {run_data['pipeline']}", anchor=False)
        st.markdown(status_badge_markdown(status))

    st.table(
        {
            "Origem": format_trigger_run(run_data.get("trigger")),
            "Início": format_datetime_br(run_data.get("started_at")),
            "Término": format_datetime_br(run_data.get("finished_at")),
            "Duração": format_duration(run_data.get("duration")),
            "Tentativas": str(run_data.get("attempts", 0)),
            "Arquivo": (
                Path(run_data["input_file"]).name
                if run_data.get("input_file")
                else "—"
            ),
        },
        border="horizontal",
        width="content",
        alt=f"Metadados da execução #{run_id} do pipeline {run_data['pipeline']}",
    )

    render_log_viewer(run_data, key_prefix="dialog", code_height=420)


def upload_signature(uploaded_file: Any) -> str:
    """Gera assinatura única por nome e conteúdo SHA-256 do arquivo enviado."""
    digest = hashlib.sha256(uploaded_file.getvalue()).hexdigest()[:12]
    return f"{uploaded_file.name}:{digest}"


def save_uploaded_file(
    pipeline_name: str,
    uploaded_file: Any,
    trigger_type: str,
) -> tuple[Path, int | None]:
    """Salva arquivo enviado na pasta de entrada e enfileira comando se necessário."""
    dest_dir = config.INBOX_DIR / pipeline_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(str(uploaded_file.name).replace("\\", "/")).name or "arquivo"
    dest_path = dest_dir / safe_name
    dest_path.write_bytes(uploaded_file.getvalue())

    if trigger_type.lower() != "file":
        cmd_id = db.add_command(pipeline_name, input_file=dest_path)
        return dest_path, cmd_id
    return dest_path, None
