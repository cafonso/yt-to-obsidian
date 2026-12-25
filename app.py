"""Ponto de entrada da interface web Streamlit (YouTube → Obsidian PKM)."""

from __future__ import annotations

import streamlit as st

from ui_shared import inicializar_estado_app

st.set_page_config(
    page_title="YouTube → Obsidian PKM",
    page_icon=":material/hub:",
    layout="centered",
)

inicializar_estado_app()

pagina = st.navigation(
    [
        st.Page(
            "app_pages/videos.py",
            title="Vídeos",
            icon=":material/play_arrow:",
            default=True,
            help="Processar um ou vários vídeos do YouTube ou seguir fios de vídeos citados do mesmo canal.",
        ),
        st.Page(
            "app_pages/colecoes.py",
            title="Coleções",
            icon=":material/folder:",
            help="Gerar MOC e processar playlists, disciplinas ou séries do YouTube de forma incremental.",
        ),
        st.Page(
            "app_pages/manutencao.py",
            title="Manutenção",
            icon=":material/build:",
            help="Sincronizar obras com Calibre e Zotero, atualizar cadeias de citações e rever entidades ambíguas.",
        ),
        st.Page(
            "app_pages/historico.py",
            title="Histórico",
            icon=":material/history:",
            help="Consultar e pesquisar todos os vídeos e conferências já integrados no cofre Obsidian.",
        ),
        st.Page(
            "app_pages/configuracao.py",
            title="Configuração",
            icon=":material/settings:",
            help="Definir o caminho do cofre Obsidian, biblioteca Calibre, data do diário e estado das integrações.",
        ),
    ],
    position="top",
)

st.title(pagina.title, icon=pagina.icon)

pagina.run()
