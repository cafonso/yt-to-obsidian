"""Página de processamento de coleções, playlists, disciplinas e séries."""

from __future__ import annotations

from contextlib import redirect_stdout

import streamlit as st

import servicos
from analyzer import QuotaExhaustedError, VideoAnalyzer
from extrator import YouTubeExtractor
from ui_shared import (
    StreamlitLogStream,
    criar_vault_writer_app,
    inicializar_estado_app,
    obter_biblioteca_calibre,
    obter_catalogo_zotero_app,
    obter_data_leitura,
    obter_modo_conferencia,
    obter_vault_path,
    render_resumo_cofre,
    validar_cofre_ou_erro,
)
from utils import capturar_progresso

inicializar_estado_app()

TIPOS_COLECAO = {
    "Playlist": "playlist",
    "Disciplina": "disciplina",
    "Série": "serie",
}

render_resumo_cofre(mostrar_opcoes_processamento=True)

url_colecao = st.text_input(
    "URL da playlist ou coleção do YouTube",
    placeholder="https://www.youtube.com/playlist?list=...",
    key="colecao_url_input",
).strip()

col_tipo, col_proc = st.columns([1.4, 1.6], vertical_alignment="bottom")
with col_tipo:
    tipo_label = st.segmented_control(
        "Tipo de coleção",
        options=list(TIPOS_COLECAO.keys()),
        default="Playlist",
        key="colecao_tipo_segmented",
    )
    tipo_colecao_ui = TIPOS_COLECAO.get(tipo_label or "Playlist", "playlist")
with col_proc:
    processar_videos_col = st.toggle(
        "Processar vídeos agora",
        value=False,
        key="colecao_processar_videos",
        help="Se desligado, cria ou atualiza apenas o índice (MOC) da coleção sem gastar quota.",
    )

max_videos_raw = 0
if processar_videos_col:
    max_videos_raw = int(
        st.number_input(
            "Máximo de vídeos nesta sessão (0 = todos)",
            min_value=0,
            max_value=500,
            value=0,
            step=1,
            key="colecao_max_videos",
        )
    )

with st.expander("Personalizar coleção", icon=":material/tune:", expanded=False):
    c1, c2 = st.columns(2)
    with c1:
        nome_colecao_ui = st.text_input(
            "Nome da coleção (opcional)",
            value="",
            key="colecao_nome",
            help="Substitui o título detetado na playlist.",
        ).strip()
        prefixo_item_ui = st.text_input(
            "Prefixo dos itens (opcional)",
            value="",
            placeholder="ex.: Lição",
            key="colecao_prefixo",
        ).strip()
    with c2:
        codigo_pasta_ui = st.text_input(
            "Código da pasta (opcional)",
            value="",
            placeholder="ex.: SO2026",
            key="colecao_codigo_pasta",
        ).strip()
        tags_extra_raw = st.text_input(
            "Tags extra (espaços ou vírgulas)",
            value="",
            placeholder="ex.: python pkm",
            key="colecao_tags_extra",
        ).strip()

    bonus_ultimos_ui = int(
        st.number_input(
            "Últimos N itens como bónus",
            min_value=0,
            max_value=500,
            value=0,
            step=1,
            key="colecao_bonus_ultimos",
        )
    )
    rotulo_bonus_ui = "Bónus"
    saltar_bonus_col = False
    if bonus_ultimos_ui > 0:
        cb1, cb2 = st.columns(2, vertical_alignment="bottom")
        with cb1:
            rotulo_bonus_ui = (
                st.text_input(
                    "Rótulo dos bónus",
                    value="Bónus",
                    key="colecao_rotulo_bonus",
                ).strip()
                or "Bónus"
            )
        with cb2:
            if processar_videos_col:
                saltar_bonus_col = st.toggle(
                    "Saltar itens bónus",
                    value=False,
                    key="colecao_saltar_bonus",
                )

rotulo_botao = "Processar coleção e vídeos" if processar_videos_col else "Gerar ou atualizar MOC"
iniciar_colecao = st.button(
    rotulo_botao,
    type="primary",
    icon=":material/play_arrow:",
    width="stretch",
    key="colecao_iniciar_btn",
)

if iniciar_colecao:
    vault_path = obter_vault_path()
    if not validar_cofre_ou_erro(vault_path):
        st.stop()

    if not url_colecao or not servicos.url_tem_playlist(url_colecao):
        st.warning(
            "Introduza um URL de playlist ou coleção do YouTube válido (com `list=...`).",
            icon=":material/warning:",
        )
    else:
        biblioteca_calibre = obter_biblioteca_calibre()
        catalogo_zotero_col = obter_catalogo_zotero_app()
        tags_extra_list = [
            t.strip() for t in tags_extra_raw.replace(",", " ").split() if t.strip()
        ] or None
        max_videos_efetivo = max_videos_raw if max_videos_raw > 0 else None

        extrator_col = YouTubeExtractor()
        analyzer_col = VideoAnalyzer(vault_path=vault_path)
        writer_col = criar_vault_writer_app(
            vault_path,
            validar_links=bool(st.session_state["cfg_validar_links"]),
            biblioteca_calibre=biblioteca_calibre,
            catalogo_zotero=catalogo_zotero_col,
        )

        with st.status("A processar coleção...", expanded=True) as status_col:
            st.caption(
                "Evite mudar de página durante a execução; o MOC guarda o progresso já concluído."
            )
            log_area_col = st.empty()
            stream_logs_col = StreamlitLogStream(log_area_col)

            with capturar_progresso(stream_logs_col.registar), redirect_stdout(stream_logs_col):
                try:
                    caminho_moc_res = servicos.processar_colecao(
                        url_colecao,
                        extrator_col,
                        analyzer_col,
                        writer_col,
                        tipo_colecao=tipo_colecao_ui,
                        nome_colecao=nome_colecao_ui or None,
                        codigo_pasta=codigo_pasta_ui or None,
                        prefixo_item=prefixo_item_ui or None,
                        bonus_ultimos=bonus_ultimos_ui,
                        rotulo_bonus=rotulo_bonus_ui,
                        tags_extra=tags_extra_list,
                        processar_videos=processar_videos_col,
                        saltar_bonus=saltar_bonus_col,
                        max_videos=max_videos_efetivo,
                        forcar=bool(st.session_state["cfg_forcar"]),
                        modo_conferencia=obter_modo_conferencia(),
                        vault_path=vault_path,
                        data_leitura=obter_data_leitura().isoformat(),
                        profundidade_citacoes=int(st.session_state["cfg_profundidade_citacoes"]),
                    )
                except QuotaExhaustedError:
                    status_col.update(label="Quota da API esgotada", state="error")
                    msg_err = (
                        "Quota da API Gemini esgotada durante o processamento da coleção. "
                        "O MOC foi guardado com o progresso atual para retomar na próxima sessão."
                    )
                    st.session_state["ultimo_resultado_colecao"] = {
                        "tipo": "error",
                        "mensagem": msg_err,
                        "logs": stream_logs_col.buffer,
                    }
                    st.error(msg_err, icon=":material/error:")
                except Exception as exc:
                    status_col.update(label="Erro ao processar coleção", state="error")
                    msg_err = f"Erro ao processar a coleção: {exc}"
                    st.session_state["ultimo_resultado_colecao"] = {
                        "tipo": "error",
                        "mensagem": msg_err,
                        "logs": stream_logs_col.buffer,
                    }
                    st.error(msg_err, icon=":material/error:")
                else:
                    status_col.update(label="Coleção concluída", state="complete", expanded=False)
                    msg_ok = f"MOC da coleção criado/atualizado em: `{caminho_moc_res}`"
                    st.session_state["ultimo_resultado_colecao"] = {
                        "tipo": "success",
                        "mensagem": msg_ok,
                        "logs": stream_logs_col.buffer,
                    }
                    st.success(msg_ok, icon=":material/check_circle:")
else:
    ultimo_col = st.session_state.get("ultimo_resultado_colecao")
    if ultimo_col:
        with st.container(border=True):
            c_hdr, c_clr = st.columns([4, 1], vertical_alignment="center")
            with c_hdr:
                st.subheader("Último resultado")
            with c_clr:
                if st.button(
                    "Limpar",
                    key="limpar_resultado_colecao_btn",
                    icon=":material/delete:",
                    width="stretch",
                ):
                    st.session_state.pop("ultimo_resultado_colecao", None)
                    st.rerun()
            if ultimo_col["tipo"] == "success":
                st.success(ultimo_col["mensagem"], icon=":material/check_circle:")
            else:
                st.error(ultimo_col["mensagem"], icon=":material/error:")
            logs_col = (ultimo_col.get("logs") or "").strip()
            if logs_col:
                with st.expander("Ver logs da última execução", expanded=False):
                    st.code("\n".join(logs_col.splitlines()[-60:]), language="text")
