"""Página de consulta e pesquisa do histórico de vídeos integrados."""

from __future__ import annotations

import streamlit as st

import servicos
from ui_shared import inicializar_estado_app, obter_vault_path, render_resumo_cofre

inicializar_estado_app()

render_resumo_cofre()

vault_path = obter_vault_path()
caminho_hist = servicos.resolver_caminho_historico(vault_path)
historico = servicos.carregar_historico(caminho_hist)

if not historico:
    st.info(
        f"Ainda não existem vídeos registados em `{caminho_hist.name}`.",
        icon=":material/info:",
    )
else:
    registos_todos = [
        {
            "ID": vid,
            "Título": info.get("titulo", "-"),
            "Canal": info.get("canal", "-"),
            "Data": info.get("data_leitura", "-"),
            "Tipo": info.get("tipo", "video"),
            "Nota": info.get("nota", "-"),
        }
        for vid, info in reversed(list(historico.items()))
    ]

    @st.fragment
    def _render_historico_filtravel() -> None:
        tipos_disponiveis = sorted({r["Tipo"] for r in registos_todos})

        col_pesq, col_tipo = st.columns([2.2, 1.0], vertical_alignment="bottom")
        with col_pesq:
            pesquisa = st.text_input(
                "Pesquisar no histórico",
                placeholder="Filtrar por título, canal ou ID...",
                key="historico_pesquisa_input",
                label_visibility="collapsed",
            ).strip().lower()
        with col_tipo:
            filtro_tipo = st.selectbox(
                "Tipo",
                options=["Todos"] + tipos_disponiveis,
                index=0,
                key="historico_tipo_select",
                label_visibility="collapsed",
            )

        filtrados = registos_todos
        if filtro_tipo != "Todos":
            filtrados = [r for r in filtrados if r["Tipo"] == filtro_tipo]
        if pesquisa:
            filtrados = [
                r
                for r in filtrados
                if pesquisa in str(r["Título"]).lower()
                or pesquisa in str(r["Canal"]).lower()
                or pesquisa in str(r["ID"]).lower()
            ]

        st.caption(f"A mostrar {len(filtrados)} de {len(registos_todos)} registo(s)")
        st.dataframe(
            filtrados,
            width="stretch",
            hide_index=True,
            alt="Histórico de vídeos e conferências integrados no cofre Obsidian",
        )

    _render_historico_filtravel()
