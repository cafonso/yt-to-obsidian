import io
import inspect
import datetime
from pathlib import Path
from contextlib import nullcontext, redirect_stdout

import streamlit as st

import config


from extrator import YouTubeExtractor, extrair_id_youtube
from analyzer import VideoAnalyzer, _resolver_caminhos_canonicalizacao, QuotaExhaustedError
from canonicalizer import ler_itens_revisao, resolver_item_revisao
from sincronizacao_obras_estado import (
    descrever_ultima_sincronizacao,
    resolver_caminho_estado_sincronizacao,
)
from vault.actualizar_fichas_obras import (
    DEFAULT_CRIAR_NOVAS_RECENTES,
    DEFAULT_DRY_RUN,
    DEFAULT_FALLBACK_DIAS,
    executar_sincronizacao_obras_padrao,
    formatar_resumo_sincronizacao_obras,
)
from vault_writer import ObsidianVaultWriter
from lote_processamento import executar_lote_com_resumo
from utils import capturar_progresso

from servicos import (
    atualizar_cadeias_citacoes,
    carregar_historico,
    processar_colecao,
    processar_fio_mesmo_canal,
    processar_um_video,
    resolver_caminho_historico as _resolver_caminho_historico,
    resolver_catalogo_zotero as _resolver_catalogo_zotero,
    url_tem_playlist as _url_tem_playlist,
)



st.set_page_config(
    page_title="YouTube → Obsidian PKM",
    page_icon="🧠",
    layout="wide",
)

_cache_resource = getattr(st, "cache_resource", None)
if callable(_cache_resource):
    _cache_resource = _cache_resource(show_spinner=False)
else:
    def _cache_resource(fn):
        return fn


@_cache_resource
def _obter_catalogo_zotero_app() -> object | None:
    return _resolver_catalogo_zotero()


def _limpar_cache_zotero_app() -> None:
    clear_fn = getattr(_obter_catalogo_zotero_app, "clear", None)
    if callable(clear_fn):
        clear_fn()


_SESSION_STATE_FALLBACK: dict = {}


def _obter_session_state() -> dict:
    """Devolve `st.session_state` de forma segura (compatível com stubs mínimos de teste)."""
    state = getattr(st, "session_state", None)
    if state is not None:
        return state
    return _SESSION_STATE_FALLBACK


def _container_seguro(*, border: bool = True):
    container_fn = getattr(st, "container", None)
    if not callable(container_fn):
        return nullcontext()
    try:
        return container_fn(border=border)
    except TypeError:
        return container_fn()


def _criar_vault_writer_app(
    vault_path: str,
    *,
    validar_links: bool,
    biblioteca_calibre: object,
    catalogo_zotero: object | None,
) -> ObsidianVaultWriter:
    kwargs_writer = {
        "validar_links": validar_links,
        "biblioteca_calibre": biblioteca_calibre,
    }
    if catalogo_zotero is not None and "catalogo_zotero" in inspect.signature(ObsidianVaultWriter.__init__).parameters:
        kwargs_writer["catalogo_zotero"] = catalogo_zotero
    return ObsidianVaultWriter(vault_path, **kwargs_writer)

def _markdown_seguro(html: str) -> None:
    md_fn = getattr(st, "markdown", None)
    if not callable(md_fn):
        return
    try:
        md_fn(html, unsafe_allow_html=True)
    except TypeError:
        md_fn(html)

class StreamlitLogStream(io.TextIOBase):
    """Recebe eventos de progresso (e fallback de stdout) e atualiza o painel por linha."""

    def __init__(self, placeholder, max_linhas: int = 60):
        self.placeholder = placeholder
        self.max_linhas = max_linhas
        self.buffer = ""
        self._parcial = ""

    def _renderizar(self) -> None:
        linhas = self.buffer.splitlines()[-self.max_linhas:]
        self.placeholder.code("\n".join(linhas), language="text")

    def registar(self, mensagem: str) -> None:
        """Recebe uma mensagem completa via callback de progresso e renderiza uma única vez."""
        if not mensagem:
            return
        if self._parcial:
            self.buffer += self._parcial + "\n"
            self._parcial = ""
        self.buffer += mensagem.rstrip("\r\n") + "\n"
        self._renderizar()

    def write(self, text: str) -> int:
        if not text:
            return 0
        self._parcial += text
        if "\n" in self._parcial:
            partes = self._parcial.split("\n")
            self._parcial = partes.pop()
            self.buffer += "\n".join(partes) + "\n"
            self._renderizar()
        return len(text)

    def flush(self):
        if self._parcial:
            self.buffer += self._parcial + "\n"
            self._parcial = ""
            self._renderizar()


# ==============================================================================
# BARRA LATERAL: CONFIGURAÇÃO DO COFRE & OPÇÕES
# ==============================================================================
with st.sidebar:
    _markdown_seguro(
        """
        <style>
        [data-testid="stSidebar"] hr {
            margin: 0.45rem 0;
        }
        [data-testid="stSidebar"] .stMarkdown p,
        [data-testid="stSidebar"] .stCaption {
            margin-bottom: 0.25rem;
        }
        </style>
        """
    )
    
    st.header("⚙️ Configuração")

    vault_path = st.text_input(
        "Caminho do Vault Obsidian",
        value=str(config.DEFAULT_VAULT_PATH),
    )

    opcoes_calibre = [
        f"{bib.nome} ({bib.caminho})" for bib in config.BIBLIOTECAS_CALIBRE_CONHECIDAS
    ]
    opcoes_calibre.append("Outro caminho...")
    escolha_calibre = st.selectbox(
        "Biblioteca Calibre",
        options=opcoes_calibre,
        index=0,
    )
    if escolha_calibre == "Outro caminho...":
        caminho_calibre_custom = st.text_input(
            "Caminho da biblioteca Calibre",
            value=(
                str(config.BIBLIOTECA_CALIBRE_PADRAO.caminho)
                if config.BIBLIOTECA_CALIBRE_PADRAO
                else ""
            ),
        ).strip()
        if caminho_calibre_custom:
            caminho_cb = Path(caminho_calibre_custom)
            nome_cb = caminho_cb.name or str(caminho_cb)
            biblioteca_calibre = config.BibliotecaCalibreConfig(
                nome=nome_cb,
                caminho=caminho_cb,
                url_nome=nome_cb,
            )
        else:
            biblioteca_calibre = config.BIBLIOTECA_CALIBRE_PADRAO
    else:
        idx_calibre = opcoes_calibre.index(escolha_calibre)
        biblioteca_calibre = config.BIBLIOTECAS_CALIBRE_CONHECIDAS[idx_calibre]

    data_leitura = st.date_input(
        "Data de Leitura (Diário)",
        value=datetime.date.today(),
    )

    modo_conf_label = st.selectbox(
        "Modo de Processamento",
        options=[
            "Automático (Scout em longos)",
            "Forçar Conferência (--split)",
            "Nota Única Consolidada (--unico)",
        ],
        index=0,
        help="Em modo Automático, ativa o Scout em vídeos longos e trata conferências conforme detetado.",
    )
    mapa_modo = {
        "Automático (Scout em longos)": None,
        "Forçar Conferência (--split)": "split",
        "Nota Única Consolidada (--unico)": "unico",
    }
    modo_conferencia = mapa_modo[modo_conf_label]

    forcar = st.checkbox(
        "Forçar reprocessamento (--forcar)",
        value=False,
        help="Ignora o histórico e reanalisa vídeos já integrados no Obsidian.",
    )

    validar_links = st.checkbox(
        "Validar links externos ativos",
        value=True,
        help="Verifica em paralelo se os URLs extraídos respondem antes de gravar a nota.",
    )

    profundidade_citacoes = int(
        st.number_input(
            "Profundidade das citações",
            min_value=1,
            max_value=10,
            value=config.PROFUNDIDADE_CITACOES_PADRAO,
            step=1,
            key="profundidade_citacoes_input",
            help="Níveis exibidos na secção 'Cadeia de Vídeos Citados' (por omissão: 2).",
        )
    )
    if st.button(
        "🕸️ Atualizar cadeias de citações",
        width="stretch",
        key="atualizar_cadeias_sidebar_btn",
    ):
        stats_cad = atualizar_cadeias_citacoes(
            vault_path=vault_path,
            max_depth=profundidade_citacoes,
        )
        st.success(
            f"Cadeias atualizadas: {stats_cad['atualizadas']} alterada(s) "
            f"({stats_cad['com_cadeia']}/{stats_cad['analisadas']} com nível ≥ 2)."
        )

    st.divider()

    catalogo_zotero = _obter_catalogo_zotero_app()
    texto_zotero = "Zotero: desativado ou indisponível"
    if catalogo_zotero is not None:
        total_itens = getattr(catalogo_zotero, "total_itens", None)
        if total_itens is None:
            entradas = getattr(catalogo_zotero, "entradas", None) or getattr(catalogo_zotero, "itens", None)
            total_itens = len(entradas) if entradas is not None else None
        if total_itens is not None:
            texto_zotero = f"Zotero: ativo ({total_itens} itens)"
        else:
            texto_zotero = "Zotero: ativo"

    nome_calibre_estado = biblioteca_calibre.nome if biblioteca_calibre else "desativado"
    resumo_estado = (
        f"**{texto_zotero}**  \n"
        f"Modelo principal: `{config.MODELO_GEMINI}`  \n"
        f"Fallback: `{config.FALLBACK_MODEL}`  \n"
        f"Calibre: `{nome_calibre_estado}`"
    )
    if callable(getattr(st, "markdown", None)):
        st.markdown(resumo_estado)

    if st.button(
        "🔄 Recarregar catálogo Zotero",
        width="stretch",
        key="recarregar_zotero_sidebar_btn",
    ):
        _limpar_cache_zotero_app()
        st.rerun()
# ==============================================================================
# ÁREA PRINCIPAL: ABAS DE TRABALHO
# ==============================================================================
st.title("🧠 YouTube to Obsidian Knowledge Graph")

tab_processar, tab_colecoes, tab_obras, tab_revisao, tab_historico = st.tabs(
    [
        "▶️ Processar Vídeos",
        "📚 Coleções / Playlists",
        "📖 Sincronizar Obras",
        "🔍 Revisão de Canonicalização",
        "🗂️ Histórico",
    ]
)

# ------------------------------------------------------------------------------
# ABA 1: PROCESSAR URLs
# ------------------------------------------------------------------------------
with tab_processar:
    urls_texto = st.text_area(
        "Cole um ou vários URLs do YouTube (um por linha):",
        height=140,
        placeholder="https://www.youtube.com/watch?v=...\nhttps://youtu.be/...",
    )

    col_btn, col_fio, col_fio_max = st.columns([1.2, 1.8, 1.0])
    with col_btn:
        iniciar = st.button("🚀 Iniciar Extração", type="primary", width='stretch')
    with col_fio:
        seguir_fio = st.checkbox(
            "Seguir fio do mesmo canal (--seguir-fio)",
            value=False,
            key="seguir_fio_checkbox",
            help="Segue automaticamente vídeos citados do mesmo canal até à profundidade da barra lateral.",
        )
    with col_fio_max:
        max_videos_fio_raw = int(
            st.number_input(
                "Máx. vídeos no fio (0 = todos)",
                min_value=0,
                max_value=200,
                value=5,
                step=1,
                key="max_videos_fio_input",
            )
        )

    if iniciar:
        linhas_raw = []
        for linha in urls_texto.splitlines():
            linha_limpa = linha.strip()
            if linha_limpa and not linha_limpa.startswith("#"):
                # Divide por espaços e pega apenas no primeiro item (o URL limpo),
                # ignorando flags coladas à frente como --forcar ou --unico
                url_puro = linha_limpa.split()[0]
                linhas_raw.append(url_puro)

        if not linhas_raw:
            st.warning("Introduza pelo menos um URL do YouTube válido.")
        else:
            urls_validos = []
            for u in linhas_raw:
                vid = extrair_id_youtube(u)
                if vid and len(vid) == 11:
                    urls_validos.append(u)
                else:
                    st.error(f"URL inválido ignorado: `{u}`")

            if urls_validos:
                barra = st.progress(0, text="A inicializar pipeline...")
                status_box = st.empty()
                st.subheader("📡 Progresso em Tempo Real (Scout / Map-Reduce / Vault)")
                log_area = st.empty()

                extrator = YouTubeExtractor()
                analyzer = VideoAnalyzer(vault_path=vault_path)
                
                catalogo_zotero = _obter_catalogo_zotero_app()
                writer = _criar_vault_writer_app(
                    vault_path,
                    validar_links=validar_links,
                    biblioteca_calibre=biblioteca_calibre,
                    catalogo_zotero=catalogo_zotero,
                )

                
                
                stream_logs = StreamlitLogStream(log_area)
                data_leitura_iso = data_leitura.isoformat()

                def _correr_item(url_item: str, forcar_item: bool) -> bool:
                    if seguir_fio:
                        estado_fio = processar_fio_mesmo_canal(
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
                        )
                        return bool(estado_fio and estado_fio.visited)
                    return processar_um_video(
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

                with capturar_progresso(stream_logs.registar), redirect_stdout(stream_logs):
                    try:
                        resumo = executar_lote_com_resumo(
                            urls_validos=urls_validos,
                            forcar=forcar,
                            vault_path=vault_path,
                            processar_fn=_correr_item,
                            extrair_id_fn=extrair_id_youtube,
                            resolver_hist_fn=_resolver_caminho_historico,
                            carregar_hist_fn=carregar_historico,
                            estado_pipeline=getattr(analyzer, "estado_pipeline", None),
                            on_inicio_item=lambda idx, total, u: status_box.info(
                                f"A processar [{idx}/{total}]: `{u}`"
                            ),
                            on_fim_item=lambda idx, total, _item: barra.progress(
                                idx / total, text=f"Concluído(s) {idx}/{total} vídeo(s)"
                            ),
                        )
                    except QuotaExhaustedError as q:
                        contexto = getattr(q, "contexto", "video")
                        if contexto == "segmento":
                            st.error("⚠️ Quota da API Gemini esgotada. Não é possível continuar a processar este vídeo.")
                        else:
                            st.error("⚠️ Quota da API Gemini esgotada. Não é possível processar mais vídeos nesta sessão.")
                        st.info("A quota é reposta diariamente. Os vídeos já processados estão no histórico e serão saltados na próxima execução.")
                        st.stop()

                stats = resumo.stats
                resumo_stats = resumo.resumo_texto

                if stats.falhas == 0 and not resumo.avisos_detalhes:
                    status_tipo = "success"
                    status_msg = (
                        f"🎉 Concluído! {stats.novos_integrados}/{stats.total_validos} vídeo integrado no Obsidian.\n\n{resumo_stats}"
                        if stats.novos_integrados == 1
                        else f"🎉 Concluído! {stats.novos_integrados}/{stats.total_validos} vídeos integrados no Obsidian.\n\n{resumo_stats}"
                    )
                    status_box.success(status_msg)
                elif stats.falhas == 0:
                    status_tipo = "success"
                    status_msg = f"🎉 Concluído! {resumo_stats}"
                    status_box.success(status_msg)
                else:
                    status_tipo = "warning"
                    status_msg = f"⚠️ Terminado com falhas. {resumo_stats}"
                    status_box.warning(status_msg)

                for av in resumo.avisos_detalhes:
                    st.info(av)
                for err in resumo.erros_detalhes:
                    st.error(err)

                session_state = _obter_session_state()
                session_state["ultimo_resultado_videos"] = {
                    "status_tipo": status_tipo,
                    "status_msg": status_msg,
                    "avisos": list(resumo.avisos_detalhes),
                    "erros": list(resumo.erros_detalhes),
                    "logs": stream_logs.buffer,
                }
    else:
        session_state = _obter_session_state()
        ultimo_vid = session_state.get("ultimo_resultado_videos")
        if ultimo_vid:
            col_res_hdr, col_res_clr = st.columns([4, 1])
            with col_res_hdr:
                st.subheader("📋 Último resultado")
            with col_res_clr:
                if st.button("Limpar resultado", key="limpar_resultado_videos_btn", width="stretch"):
                    session_state.pop("ultimo_resultado_videos", None)
                    st.rerun()
            if ultimo_vid["status_tipo"] == "success":
                st.success(ultimo_vid["status_msg"])
            else:
                st.warning(ultimo_vid["status_msg"])
            for av in ultimo_vid.get("avisos", []):
                st.info(av)
            for err in ultimo_vid.get("erros", []):
                st.error(err)
            logs_guardados = (ultimo_vid.get("logs") or "").strip()
            if logs_guardados:
                with st.expander("Ver logs da última execução", expanded=False):
                    code_fn = getattr(st, "code", None)
                    if callable(code_fn):
                        code_fn("\n".join(logs_guardados.splitlines()[-60:]), language="text")


# ------------------------------------------------------------------------------
# ABA 2: COLEÇÕES / PLAYLISTS / DISCIPLINAS / SÉRIES
# ------------------------------------------------------------------------------
with tab_colecoes:
    url_colecao = st.text_input(
        "URL da playlist ou coleção do YouTube",
        placeholder="https://www.youtube.com/playlist?list=...",
        key="colecao_url_input",
    ).strip()

    with st.expander("Opções da coleção", expanded=True):
        c_col1, c_col2, c_col3 = st.columns(3)
        with c_col1:
            tipo_colecao_ui = st.selectbox(
                "Tipo de coleção",
                options=["playlist", "disciplina", "serie"],
                index=0,
                key="colecao_tipo",
            )
            nome_colecao_ui = st.text_input(
                "Nome da coleção (opcional)",
                value="",
                key="colecao_nome",
                help="Substitui o título detetado na playlist.",
            ).strip()
        with c_col2:
            codigo_pasta_ui = st.text_input(
                "Código da pasta (opcional)",
                value="",
                placeholder="ex.: SO2026",
                key="colecao_codigo_pasta",
            ).strip()
            prefixo_item_ui = st.text_input(
                "Prefixo dos itens (opcional)",
                value="",
                placeholder="ex.: Lição",
                key="colecao_prefixo",
            ).strip()
        with c_col3:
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
            rotulo_bonus_ui = st.text_input(
                "Rótulo dos bónus",
                value="Bónus",
                key="colecao_rotulo_bonus",
            ).strip() or "Bónus"

        c_col4, c_col5, c_col6 = st.columns([2, 1, 1])
        with c_col4:
            tags_extra_raw = st.text_input(
                "Tags extra (separadas por espaços ou vírgulas)",
                value="",
                placeholder="ex.: python pkm sistemas",
                key="colecao_tags_extra",
            ).strip()
        with c_col5:
            processar_videos_col = st.checkbox(
                "Processar vídeos",
                value=False,
                key="colecao_processar_videos",
                help="Se desmarcado, gera/atualiza apenas o MOC da coleção.",
            )
            saltar_bonus_col = st.checkbox(
                "Saltar bónus",
                value=False,
                key="colecao_saltar_bonus",
            )
        with c_col6:
            max_videos_raw = int(
                st.number_input(
                    "Máx. vídeos na sessão (0 = todos)",
                    min_value=0,
                    max_value=500,
                    value=0,
                    step=1,
                    key="colecao_max_videos",
                )
            )

    col_btn_col, _ = st.columns([1, 3])
    with col_btn_col:
        iniciar_colecao = st.button(
            "📚 Processar Coleção",
            type="primary",
            width="stretch",
            key="colecao_iniciar_btn",
        )

    if iniciar_colecao:
        if not url_colecao or not _url_tem_playlist(url_colecao):
            st.warning("Introduza um URL de playlist/coleção do YouTube válido (com `list=...`).")
        else:
            tags_extra_list = [
                t.strip()
                for t in tags_extra_raw.replace(",", " ").split()
                if t.strip()
            ] or None
            max_videos_efetivo = max_videos_raw if max_videos_raw > 0 else None

            status_col = st.empty()
            st.subheader("📡 Progresso da Coleção")
            log_area_col = st.empty()

            extrator_col = YouTubeExtractor()
            analyzer_col = VideoAnalyzer(vault_path=vault_path)
            catalogo_zotero_col = _obter_catalogo_zotero_app()
            writer_col = _criar_vault_writer_app(
                vault_path,
                validar_links=validar_links,
                biblioteca_calibre=biblioteca_calibre,
                catalogo_zotero=catalogo_zotero_col,
            )

            stream_logs_col = StreamlitLogStream(log_area_col)
            status_col.info(f"A processar coleção: `{url_colecao}`")

            with capturar_progresso(stream_logs_col.registar), redirect_stdout(stream_logs_col):
                try:
                    caminho_moc_res = processar_colecao(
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
                        forcar=forcar,
                        modo_conferencia=modo_conferencia,
                        vault_path=vault_path,
                        data_leitura=data_leitura.isoformat(),
                        profundidade_citacoes=profundidade_citacoes,
                    )
                except QuotaExhaustedError:
                    status_col.error(
                        "⚠️ Quota da API Gemini esgotada durante o processamento da coleção. "
                        "O MOC foi guardado com o progresso atual para retomar na próxima sessão."
                    )
                except Exception as exc:
                    status_col.error(f"❌ Erro ao processar a coleção: {exc}")
                else:
                    status_col.success(f"✓ MOC da coleção criado/atualizado em: `{caminho_moc_res}`")


# ------------------------------------------------------------------------------
# ABA 2: SINCRONIZAR OBRAS (CALIBRE + ZOTERO)
# ------------------------------------------------------------------------------
with tab_obras:
    estado_sync_path = resolver_caminho_estado_sincronizacao()
    ultima_sync_desc = descrever_ultima_sincronizacao(
        estado_sync_path, fallback_dias=DEFAULT_FALLBACK_DIAS
    )

    with st.expander("Opções de sincronização", expanded=True):
        col_opt1, col_opt2, col_opt3 = st.columns([1, 1, 1])
        with col_opt1:
            dry_run_obras = st.checkbox(
                "Dry-run (simular sem gravar)",
                value=DEFAULT_DRY_RUN,
            )
        with col_opt2:
            criar_novas_obras = st.checkbox(
                "Criar fichas recentes",
                value=DEFAULT_CRIAR_NOVAS_RECENTES,
            )
        with col_opt3:
            fallback_dias_obras = int(
                st.number_input(
                    "Fallback (dias)",
                    min_value=1,
                    max_value=365,
                    value=DEFAULT_FALLBACK_DIAS,
                    step=1,
                )
            )

    col_sync_btn, col_sync_info = st.columns([1.4, 2.6])
    with col_sync_btn:
        sincronizar_obras_btn = st.button(
            "🔄 Sincronizar obras",
            type="primary",
            width="stretch",
        )
    with col_sync_info:
        st.caption(
            f"Última sincronização: `{ultima_sync_desc}` | Estado: `{estado_sync_path.as_posix()}`"
        )

    if sincronizar_obras_btn:
        catalogo_zotero_atual = _obter_catalogo_zotero_app()
        writer_obras = _criar_vault_writer_app(
            vault_path,
            validar_links=validar_links,
            biblioteca_calibre=biblioteca_calibre,
            catalogo_zotero=catalogo_zotero_atual,
        )
        resultado_sync, estado_efetivo = executar_sincronizacao_obras_padrao(
            writer_obras,
            catalogo_zotero=catalogo_zotero_atual,
            criar_novas_recentes=criar_novas_obras,
            fallback_dias=fallback_dias_obras,
            dry_run=dry_run_obras,
            caminho_estado=estado_sync_path,
        )
        resumo_sync = formatar_resumo_sincronizacao_obras(
            resultado_sync,
            estado_efetivo,
        )
        rec = resultado_sync.reconciliacao
        eh_dry_run = resultado_sync.dry_run
        acao_alt = "Seria alterada" if eh_dry_run else "Alterada"
        acao_cri = "Seria criada" if eh_dry_run else "Criada"
        itens_detalhe = [
            {"Ação": acao_alt, "Ficheiro": nome}
            for nome in rec.fichas_alteradas
        ] + [
            {"Ação": acao_cri, "Ficheiro": nome}
            for nome in resultado_sync.fichas_criadas
        ]
        _obter_session_state()["ultimo_resultado_obras"] = {
            "resumo": resumo_sync,
            "dry_run": eh_dry_run,
            "atualizadas": rec.atualizadas,
            "total_fichas": rec.total_fichas,
            "novas_criadas": resultado_sync.novas_criadas,
            "matches_calibre": rec.matches_calibre,
            "matches_zotero": rec.matches_zotero,
            "itens_detalhe": itens_detalhe,
        }

    dados_sync = _obter_session_state().get("ultimo_resultado_obras")
    if dados_sync:
        eh_dry_run = dados_sync["dry_run"]
        if eh_dry_run:
            st.info(dados_sync["resumo"])
        else:
            st.success(dados_sync["resumo"])

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            st.metric(
                "A alterar" if eh_dry_run else "Reconciliadas",
                f"{dados_sync['atualizadas']}/{dados_sync['total_fichas']}",
            )
        with c2:
            st.metric(
                "A criar" if eh_dry_run else "Novas criadas",
                dados_sync["novas_criadas"],
            )
        with c3:
            st.metric("Calibre", dados_sync["matches_calibre"])
        with c4:
            st.metric("Zotero", dados_sync["matches_zotero"])

        itens_detalhe = dados_sync["itens_detalhe"]
        titulo_expander = (
            "Detalhes das alterações simuladas (dry-run)"
            if eh_dry_run
            else "Detalhes de fichas alteradas e criadas"
        )
        with st.expander(titulo_expander, expanded=bool(itens_detalhe)):
            if itens_detalhe:
                st.dataframe(itens_detalhe, width="stretch", hide_index=True)
            else:
                st.caption(
                    "Nenhuma alteração ou nova ficha seria criada nesta simulação."
                    if eh_dry_run
                    else "Sem alterações ou novas fichas nesta execução."
                )

# ------------------------------------------------------------------------------
# ABA 4: REVISÃO DE CANONICALIZAÇÃO (revisao.md)
# ------------------------------------------------------------------------------
with tab_revisao:
    aliases_path, decisoes_path, revisao_path = _resolver_caminhos_canonicalizacao(vault_path)
    caminho_rev = Path(revisao_path)
    st.caption(f"Ficheiro monitorizado: `{caminho_rev.resolve()}`")

    if st.button("🔄 Atualizar lista de revisão", key="atualizar_lista_revisao_btn"):
        st.rerun()

    if caminho_rev.exists():
        itens_rev = ler_itens_revisao(caminho_rev)
        conteudo_rev = caminho_rev.read_text(encoding="utf-8").strip()
        if itens_rev:
            st.caption(
                f"{len(itens_rev)} par(es) ambíguo(s) pendente(s). "
                "Aprovar grava em `aliases.yaml`; manter separado regista como entidade distinta."
            )
            for idx, item in enumerate(itens_rev):
                with _container_seguro(border=True):
                    col_txt, col_ok, col_sep = st.columns([3.2, 1.1, 1.2])
                    with col_txt:
                        st.markdown(f"**{item.tipo}**: `{item.raw}` → `{item.canonical}`")
                        if item.score is not None:
                            st.caption(f"Score: {item.score} | Método: {item.metodo}")
                    with col_ok:
                        if st.button(
                            "✅ Aprovar fusão",
                            key=f"rev_aprovar_{idx}_{item.tipo}_{item.raw}",
                            width="stretch",
                        ):
                            resolver_item_revisao(
                                aliases_path, decisoes_path, caminho_rev, item, acao="aprovar"
                            )
                            st.rerun()
                    with col_sep:
                        if st.button(
                            "❌ Manter separado",
                            key=f"rev_rejeitar_{idx}_{item.tipo}_{item.raw}",
                            width="stretch",
                        ):
                            resolver_item_revisao(
                                aliases_path, decisoes_path, caminho_rev, item, acao="rejeitar"
                            )
                            st.rerun()

            with st.expander("Ver revisao.md bruto", expanded=False):
                st.markdown(conteudo_rev)
        elif conteudo_rev:
            st.markdown(conteudo_rev)
        else:
            st.success("✓ `revisao.md` está vazio — não existem pares ambíguos pendentes.")
    else:
        st.info("ℹ️ O ficheiro `revisao.md` ainda não foi criado (nenhum par ambíguo detetado até agora).")


# ------------------------------------------------------------------------------
# ABA 3: HISTÓRICO DE VÍDEOS PROCESSADOS
# ------------------------------------------------------------------------------
with tab_historico:
    caminho_hist = _resolver_caminho_historico(vault_path)
    historico = carregar_historico(caminho_hist)
    if not historico:
        st.info(f"Ainda não existem vídeos registados em `{caminho_hist.name}`.")
    else:
        st.metric("Total de Vídeos/Conferências Integrados", len(historico))
        registos = [
            {
                "ID": vid,
                "Título": info.get("titulo", "-"),
                "Canal": info.get("canal", "-"),
                "Data Leitura": info.get("data_leitura", "-"),
                "Tipo": info.get("tipo", "video"),
                "Nota": info.get("nota", "-"),
            }
            for vid, info in reversed(list(historico.items()))
        ]
        st.dataframe(registos, width='stretch', hide_index=True)