"""Página de processamento de vídeos individuais ou em lote."""

from __future__ import annotations

from contextlib import redirect_stdout

import streamlit as st

import config
import servicos
from analyzer import QuotaExhaustedError, VideoAnalyzer
from extrator import YouTubeExtractor, extrair_id_youtube
from lote_processamento import executar_lote_com_resumo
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

render_resumo_cofre(mostrar_opcoes_processamento=True)

urls_texto = st.text_area(
    "URLs do YouTube (um por linha)",
    height=130,
    placeholder="https://www.youtube.com/watch?v=...\nhttps://youtu.be/...",
    key="videos_urls_input",
)

col_btn, col_fio = st.columns([1.2, 2.0], vertical_alignment="center")
with col_btn:
    iniciar = st.button(
        "Iniciar extração",
        type="primary",
        icon=":material/play_arrow:",
        width="stretch",
        key="videos_iniciar_btn",
    )
with col_fio:
    seguir_fio = st.toggle(
        "Seguir fio de vídeos citados do mesmo canal",
        value=False,
        key="seguir_fio_toggle",
        help="Percorre automaticamente vídeos citados do mesmo canal de forma retomável.",
    )

max_videos_fio_raw = 5
pausa_fio_segundos = int(getattr(config, "PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS", 120))
profundidade_citacoes = int(st.session_state["cfg_profundidade_citacoes"])

if seguir_fio:
    with st.container(border=True):
        c_max_fio, c_pausa_fio = st.columns(2)
        with c_max_fio:
            max_videos_fio_raw = int(
                st.number_input(
                    "Máximo de vídeos no fio (0 = todos)",
                    min_value=0,
                    max_value=200,
                    value=5,
                    step=1,
                    key="max_videos_fio_input",
                )
            )
        with c_pausa_fio:
            pausa_fio_segundos = int(
                st.number_input(
                    "Pausa entre vídeos (segundos)",
                    min_value=0,
                    max_value=600,
                    value=int(getattr(config, "PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS", 120)),
                    step=15,
                    key="pausa_fio_segundos_input",
                    help="Intervalo de espera antes de processar o vídeo seguinte do fio para evitar erros 429.",
                )
            )
        st.caption(
            f"Profundidade das citações: `{profundidade_citacoes}` (alterável em **Configuração**)."
        )

vault_path = obter_vault_path()
biblioteca_calibre = obter_biblioteca_calibre()
modo_conferencia = obter_modo_conferencia()
forcar_ativo = bool(st.session_state["cfg_forcar"])
validar_links_ativo = bool(st.session_state["cfg_validar_links"])
data_leitura_iso = obter_data_leitura().isoformat()

if iniciar:
    if not validar_cofre_ou_erro(vault_path):
        st.stop()

    linhas_raw = []
    for linha in urls_texto.splitlines():
        linha_limpa = linha.strip()
        if linha_limpa and not linha_limpa.startswith("#"):
            linhas_raw.append(linha_limpa.split()[0])

    if not linhas_raw:
        st.warning("Introduza pelo menos um URL do YouTube válido.", icon=":material/warning:")
    else:
        urls_validos = []
        for u in linhas_raw:
            vid = extrair_id_youtube(u)
            if vid and len(vid) == 11:
                urls_validos.append(u)
            else:
                st.error(f"URL inválido ignorado: `{u}`", icon=":material/error:")

        if urls_validos:
            extrator = YouTubeExtractor()
            analyzer = VideoAnalyzer(vault_path=vault_path)
            catalogo_zotero = obter_catalogo_zotero_app()
            writer = criar_vault_writer_app(
                vault_path,
                validar_links=validar_links_ativo,
                biblioteca_calibre=biblioteca_calibre,
                catalogo_zotero=catalogo_zotero,
            )

            with st.status("A processar vídeos...", expanded=True) as status_box:
                st.caption(
                    "Evite mudar de página durante a execução; os vídeos já concluídos ficam guardados no histórico."
                )
                barra = st.progress(0, text="A inicializar pipeline...")
                item_label = st.empty()
                log_area = st.empty()
                stream_logs = StreamlitLogStream(log_area)

                def _correr_item(url_item: str, forcar_item: bool) -> bool:
                    if seguir_fio:
                        estado_fio = servicos.processar_fio_mesmo_canal(
                            url_item,
                            extrator,
                            analyzer,
                            writer,
                            max_depth=profundidade_citacoes,
                            max_videos=max_videos_fio_raw if max_videos_fio_raw > 0 else None,
                            forcar=forcar_item,
                            modo_conferencia=modo_conferencia,
                            vault_path=vault_path,
                            data_leitura=data_leitura_iso,
                            pausa_entre_videos=pausa_fio_segundos,
                        )
                        return bool(estado_fio and estado_fio.visited)
                    return servicos.processar_um_video(
                        url=url_item,
                        extrator=extrator,
                        analyzer=analyzer,
                        writer=writer,
                        forcar=forcar_item,
                        data_leitura=data_leitura_iso,
                        modo_conferencia=modo_conferencia,
                        vault_path=vault_path,
                        profundidade_citacoes=profundidade_citacoes,
                    )

                def _on_inicio_item(idx: int, total: int, u: str) -> None:
                    item_label.caption(f"A processar [{idx}/{total}]: `{u}`")

                def _on_fim_item(idx: int, total: int, _item: object) -> None:
                    barra.progress(idx / total, text=f"Concluído(s) {idx}/{total} vídeo(s)")

                with capturar_progresso(stream_logs.registar), redirect_stdout(stream_logs):
                    try:
                        resumo = executar_lote_com_resumo(
                            urls_validos=urls_validos,
                            forcar=forcar_ativo,
                            vault_path=vault_path,
                            processar_fn=_correr_item,
                            extrair_id_fn=extrair_id_youtube,
                            resolver_hist_fn=servicos.resolver_caminho_historico,
                            carregar_hist_fn=servicos.carregar_historico,
                            estado_pipeline=getattr(analyzer, "estado_pipeline", None),
                            on_inicio_item=_on_inicio_item,
                            on_fim_item=_on_fim_item,
                        )
                    except QuotaExhaustedError as q:
                        status_box.update(label="Quota da API esgotada", state="error")
                        contexto = getattr(q, "contexto", "video")
                        if contexto == "segmento":
                            st.error(
                                "Quota da API Gemini esgotada. Não é possível continuar a processar este vídeo.",
                                icon=":material/error:",
                            )
                        else:
                            st.error(
                                "Quota da API Gemini esgotada. Não é possível processar mais vídeos nesta sessão.",
                                icon=":material/error:",
                            )
                        st.info(
                            "A quota é reposta diariamente. Os vídeos já processados estão no histórico e serão saltados na próxima execução.",
                            icon=":material/info:",
                        )
                        st.stop()

                stats = resumo.stats
                resumo_stats = resumo.resumo_texto

                if stats.falhas == 0 and not resumo.avisos_detalhes:
                    status_tipo = "success"
                    status_msg = (
                        f"Concluído: {stats.novos_integrados}/{stats.total_validos} vídeo integrado no Obsidian.\n\n{resumo_stats}"
                        if stats.novos_integrados == 1
                        else f"Concluído: {stats.novos_integrados}/{stats.total_validos} vídeos integrados no Obsidian.\n\n{resumo_stats}"
                    )
                    status_box.update(label="Processamento concluído", state="complete", expanded=False)
                elif stats.falhas == 0:
                    status_tipo = "success"
                    status_msg = f"Concluído: {resumo_stats}"
                    status_box.update(label="Processamento concluído", state="complete", expanded=False)
                else:
                    status_tipo = "warning"
                    status_msg = f"Terminado com falhas. {resumo_stats}"
                    status_box.update(label="Terminado com falhas", state="error", expanded=True)

            if status_tipo == "success":
                st.success(status_msg, icon=":material/check_circle:")
            else:
                st.warning(status_msg, icon=":material/warning:")

            for av in resumo.avisos_detalhes:
                st.info(av, icon=":material/info:")
            for err in resumo.erros_detalhes:
                st.error(err, icon=":material/error:")

            st.session_state["ultimo_resultado_videos"] = {
                "status_tipo": status_tipo,
                "status_msg": status_msg,
                "avisos": list(resumo.avisos_detalhes),
                "erros": list(resumo.erros_detalhes),
                "logs": stream_logs.buffer,
            }
else:
    ultimo_vid = st.session_state.get("ultimo_resultado_videos")
    if ultimo_vid:
        with st.container(border=True):
            col_hdr, col_clr = st.columns([4, 1], vertical_alignment="center")
            with col_hdr:
                st.subheader("Último resultado")
            with col_clr:
                if st.button(
                    "Limpar",
                    key="limpar_resultado_videos_btn",
                    icon=":material/delete:",
                    width="stretch",
                ):
                    st.session_state.pop("ultimo_resultado_videos", None)
                    st.rerun()

            if ultimo_vid["status_tipo"] == "success":
                st.success(ultimo_vid["status_msg"], icon=":material/check_circle:")
            else:
                st.warning(ultimo_vid["status_msg"], icon=":material/warning:")
            for av in ultimo_vid.get("avisos", []):
                st.info(av, icon=":material/info:")
            for err in ultimo_vid.get("erros", []):
                st.error(err, icon=":material/error:")
            logs_guardados = (ultimo_vid.get("logs") or "").strip()
            if logs_guardados:
                with st.expander("Ver logs da última execução", expanded=False):
                    st.code("\n".join(logs_guardados.splitlines()[-60:]), language="text")
