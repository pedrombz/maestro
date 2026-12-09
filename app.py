"""Painel de observabilidade e controle do Maestro · Jangadeiro (Streamlit)."""

from __future__ import annotations

import streamlit as st

import config
from core import db
from ui.helpers import ICON_PATH, LOGO_PATH, inject_brand_styles

st.set_page_config(
    page_title="Maestro · Jangadeiro",
    page_icon=str(ICON_PATH) if ICON_PATH.is_file() else ":material/hub:",
    layout="wide",
)

config.ensure_dirs()
db.init_db()
inject_brand_styles()

if LOGO_PATH.is_file():
    st.logo(
        str(LOGO_PATH),
        size="large",
        icon_image=str(ICON_PATH) if ICON_PATH.is_file() else None,
    )

page = st.navigation(
    [
        st.Page(
            "app_pages/visao_geral.py",
            title="Visão geral",
            icon=":material/space_dashboard:",
            default=True,
            help=(
                "Resumo em tempo real do motor de execução, indicadores das últimas "
                "24 horas, cartões de status por pipeline e execuções recentes."
            ),
        ),
        st.Page(
            "app_pages/pipelines.py",
            title="Pipelines",
            icon=":material/account_tree:",
            help=(
                "Gerencie seus fluxos de automação: ative ou pause agendamentos, "
                "execute manualmente e envie arquivos para processamento."
            ),
        ),
        st.Page(
            "app_pages/execucoes_logs.py",
            title="Execuções e logs",
            icon=":material/history:",
            help=(
                "Histórico completo de execuções com filtros por pipeline e resultado, "
                "além de visualizador e download de arquivos de log."
            ),
        ),
        st.Page(
            "app_pages/classificador.py",
            title="Classificador",
            icon=":material/auto_awesome:",
            help=(
                "Importe planilhas de retrancas em Excel ou CSV, execute o agente "
                "de classificação temática e extraia a base pronta."
            ),
        ),
    ],
    position="top",
)

page.run()
