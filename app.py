"""Painel de observabilidade e controle do Maestro (Streamlit)."""

from __future__ import annotations

import streamlit as st

import config
from core import db

st.set_page_config(
    page_icon=":material/hub:",
    layout="wide",
)

config.ensure_dirs()
db.init_db()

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
    ],
    position="top",
)

page.run()
