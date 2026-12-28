"""Página de configuração do cofre, opções globais de processamento e estado do sistema."""

from __future__ import annotations

import streamlit as st

import config
from ui_shared import (
    MODOS_CONFERENCIA,
    OPCAO_CALIBRE_OUTRO,
    OPCAO_ZOTERO_OUTRO,
    cofre_valido,
    descrever_zotero,
    inicializar_estado_app,
    limpar_cache_zotero_app,
    obter_biblioteca_calibre,
    obter_biblioteca_zotero,
    obter_catalogo_zotero_app,
    obter_data_leitura,
    obter_vault_path,
    opcoes_calibre_labels,
    opcoes_zotero_labels,
    zotero_caminho_valido,
)

inicializar_estado_app()

with st.container(border=True):
    st.subheader("Cofre e catálogos")

    novo_vault = st.text_input(
        "Caminho do cofre Obsidian",
        value=obter_vault_path(),
        key="cfg_vault_path_input",
    )
    st.session_state["cfg_vault_path"] = novo_vault

    if not cofre_valido(novo_vault):
        st.error(
            f"Pasta do cofre não encontrada: `{novo_vault}`.",
            icon=":material/error:",
        )

    opcoes_calibre = opcoes_calibre_labels()
    escolha_atual = st.session_state.get("cfg_calibre_escolha", opcoes_calibre[0])
    idx_atual = opcoes_calibre.index(escolha_atual) if escolha_atual in opcoes_calibre else 0

    escolha_calibre = st.selectbox(
        "Biblioteca Calibre",
        options=opcoes_calibre,
        index=idx_atual,
        key="cfg_calibre_select",
    )
    st.session_state["cfg_calibre_escolha"] = escolha_calibre

    if escolha_calibre == OPCAO_CALIBRE_OUTRO:
        caminho_custom = st.text_input(
            "Caminho da biblioteca Calibre",
            value=str(st.session_state.get("cfg_calibre_custom_path", "")),
            key="cfg_calibre_custom_input",
        ).strip()
        st.session_state["cfg_calibre_custom_path"] = caminho_custom

    opcoes_zotero = opcoes_zotero_labels()
    escolha_zot_atual = st.session_state.get("cfg_zotero_escolha", opcoes_zotero[0])
    idx_zot_atual = (
        opcoes_zotero.index(escolha_zot_atual) if escolha_zot_atual in opcoes_zotero else 0
    )

    escolha_zotero = st.selectbox(
        "Base de dados Zotero",
        options=opcoes_zotero,
        index=idx_zot_atual,
        key="cfg_zotero_select",
    )
    st.session_state["cfg_zotero_escolha"] = escolha_zotero

    if escolha_zotero == OPCAO_ZOTERO_OUTRO:
        caminho_zot_custom = st.text_input(
            "Caminho da pasta ou zotero.sqlite do Zotero",
            value=str(st.session_state.get("cfg_zotero_custom_path", "")),
            key="cfg_zotero_custom_input",
            help="Indique a pasta de dados do Zotero (que contém zotero.sqlite) ou o caminho direto para o ficheiro zotero.sqlite.",
        ).strip()
        st.session_state["cfg_zotero_custom_path"] = caminho_zot_custom
        if caminho_zot_custom and not zotero_caminho_valido(caminho_zot_custom):
            st.warning(
                f"Ficheiro `zotero.sqlite` não encontrado em `{caminho_zot_custom}`.",
                icon=":material/warning:",
            )

with st.container(border=True):
    st.subheader("Opções globais de processamento")
    st.caption("Aplicam-se automaticamente nas páginas Vídeos e Coleções.")

    modo_escolhido = st.segmented_control(
        "Modo de processamento",
        options=list(MODOS_CONFERENCIA.keys()),
        default=st.session_state["cfg_modo_conferencia_label"],
        key="cfg_modo_segmented",
        help="Automático deteta conferências em vídeos longos; Conferência divide por palestra; Nota única consolida tudo.",
    )
    if modo_escolhido:
        st.session_state["cfg_modo_conferencia_label"] = modo_escolhido

    c_opt1, c_opt2 = st.columns(2)
    with c_opt1:
        forcar = st.toggle(
            "Reprocessar vídeos já no histórico",
            value=bool(st.session_state["cfg_forcar"]),
            key="cfg_forcar_toggle",
        )
        st.session_state["cfg_forcar"] = forcar
    with c_opt2:
        validar_links = st.toggle(
            "Validar links externos ativos",
            value=bool(st.session_state["cfg_validar_links"]),
            key="cfg_validar_links_toggle",
        )
        st.session_state["cfg_validar_links"] = validar_links

    c_data, c_prof = st.columns(2)
    with c_data:
        data_leitura = st.date_input(
            "Data de leitura (diário)",
            value=obter_data_leitura(),
            key="cfg_data_leitura_input",
        )
        if data_leitura:
            st.session_state["cfg_data_leitura"] = data_leitura
    with c_prof:
        profundidade = int(
            st.number_input(
                "Profundidade das citações",
                min_value=1,
                max_value=10,
                value=int(st.session_state["cfg_profundidade_citacoes"]),
                step=1,
                key="cfg_profundidade_input",
                help="Níveis exibidos na cadeia de vídeos citados.",
            )
        )
        st.session_state["cfg_profundidade_citacoes"] = profundidade

with st.container(border=True):
    st.subheader("Estado das integrações")

    catalogo_zotero = obter_catalogo_zotero_app()
    zotero_ativo, texto_zotero = descrever_zotero(catalogo_zotero)
    biblioteca_zotero = obter_biblioteca_zotero()
    rotulo_zotero = (
        f"{biblioteca_zotero.nome} · {texto_zotero}"
        if biblioteca_zotero and zotero_ativo
        else texto_zotero
    )
    biblioteca_calibre = obter_biblioteca_calibre()
    nome_calibre = biblioteca_calibre.nome if biblioteca_calibre else "Desativado"

    with st.container(horizontal=True):
        st.badge(
            f"Zotero: {rotulo_zotero}",
            icon=":material/check_circle:" if zotero_ativo else ":material/info:",
            color="green" if zotero_ativo else "gray",
        )
        st.badge(
            f"Calibre: {nome_calibre}",
            icon=":material/book:" if biblioteca_calibre else ":material/info:",
            color="blue" if biblioteca_calibre else "gray",
        )

    st.caption(
        f"Modelo principal: `{config.MODELO_GEMINI}` · Fallback: `{config.FALLBACK_MODEL}`"
    )

    if st.button(
        "Recarregar catálogo Zotero",
        icon=":material/refresh:",
        key="recarregar_zotero_btn",
    ):
        limpar_cache_zotero_app()
        st.toast("Catálogo Zotero recarregado.")
        st.rerun()
