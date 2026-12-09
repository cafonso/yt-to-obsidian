import io
import datetime
from pathlib import Path
from contextlib import redirect_stdout

import streamlit as st

import config


from extrator import YouTubeExtractor, extrair_id_youtube
from analyzer import VideoAnalyzer, _resolver_caminhos_canonicalizacao, QuotaExhaustedError
from vault_writer import ObsidianVaultWriter
from lote_processamento import executar_lote_com_resumo

from main import (
    processar_um_video,
    carregar_historico,
    _resolver_caminho_historico,
    _resolver_catalogo_zotero,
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
    _cache_resource = lambda fn: fn


@_cache_resource

def _obter_catalogo_zotero_app() -> object | None:
    return _resolver_catalogo_zotero()


class StreamlitLogStream(io.TextIOBase):
    """Captura os prints do pipeline (Scout, Map-Reduce, Retry) e atualiza o painel em tempo real."""

    def __init__(self, placeholder):
        self.placeholder = placeholder
        self.buffer = ""

    def write(self, text: str) -> int:
        if text:
            self.buffer += text
            # Mantém as últimas 60 linhas visíveis para fluidez
            linhas = self.buffer.splitlines()[-60:]
            self.placeholder.code("\n".join(linhas), language="text")
        return len(text)

    def flush(self):
        pass


# ==============================================================================
# BARRA LATERAL: CONFIGURAÇÃO DO COFRE & OPÇÕES
# ==============================================================================
with st.sidebar:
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
            "Automático (Scout em vídeos longos)",
            "Forçar Conferência (--split)",
            "Nota Única Consolidada (--unico)",
        ],
        index=0,
    )
    mapa_modo = {
        "Automático (Scout em vídeos longos)": None,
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

    if callable(getattr(st, "caption", None)):
        st.caption(texto_zotero)

    st.divider()
    st.caption(f"Modelo principal: `{config.MODELO_GEMINI}`")
    st.caption(f"Fallback: `{config.FALLBACK_MODEL}`")
    st.caption(
        f"Calibre: `{biblioteca_calibre.nome if biblioteca_calibre else 'desativado'}`"
    )


# ==============================================================================
# ÁREA PRINCIPAL: ABAS DE TRABALHO
# ==============================================================================
st.title("🧠 YouTube to Obsidian Knowledge Graph")

tab_processar, tab_revisao, tab_historico = st.tabs(
    ["▶️ Processar Vídeos", "🔍 Revisão de Canonicalização", "📚 Histórico"]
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

    col_btn, _ = st.columns([1, 3])
    with col_btn:
        iniciar = st.button("🚀 Iniciar Extração", type="primary", width='stretch')

    if iniciar:
        linhas_raw = []
        for l in urls_texto.splitlines():
            l_limpa = l.strip()
            if l_limpa and not l_limpa.startswith("#"):
                # Divide por espaços e pega apenas no primeiro item (o URL limpo),
                # ignorando flags coladas à frente como --forcar ou --unico
                url_puro = l_limpa.split()[0]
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
                
                catalogo_zotero = _resolver_catalogo_zotero()
                
                import inspect

                kwargs_writer = {
                    "validar_links": validar_links,
                    "biblioteca_calibre": biblioteca_calibre,
                }
                if catalogo_zotero is not None and "catalogo_zotero" in inspect.signature(ObsidianVaultWriter.__init__).parameters:
                    kwargs_writer["catalogo_zotero"] = catalogo_zotero

                writer = ObsidianVaultWriter(vault_path, **kwargs_writer)

                
                
                stream_logs = StreamlitLogStream(log_area)
                data_leitura_iso = data_leitura.isoformat()

                def _correr_item(url_item: str, forcar_item: bool) -> bool:
                    return processar_um_video(
                        url=url_item,
                        extrator=extrator,
                        analyzer=analyzer,
                        writer=writer,
                        forcar=forcar_item,
                        data_leitura=data_leitura_iso,
                        modo_conferencia=modo_conferencia,
                        vault_path=vault_path,
                    )

                with redirect_stdout(stream_logs):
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
                    status_box.success(
                        f"🎉 Concluído! {stats.novos_integrados}/{stats.total_validos} vídeo integrado no Obsidian.\n\n{resumo_stats}"
                        if stats.novos_integrados == 1
                        else f"🎉 Concluído! {stats.novos_integrados}/{stats.total_validos} vídeos integrados no Obsidian.\n\n{resumo_stats}"

                    )
                elif stats.falhas == 0:
                    status_box.success(f"🎉 Concluído! {resumo_stats}")
                else:
                    status_box.warning(f"⚠️ Terminado com falhas. {resumo_stats}")

                for av in resumo.avisos_detalhes:
                    st.info(av)
                for err in resumo.erros_detalhes:
                    st.error(err)


# ------------------------------------------------------------------------------
# ABA 2: REVISÃO DE CANONICALIZAÇÃO (revisao.md)
# ------------------------------------------------------------------------------
with tab_revisao:
    _, _, revisao_path = _resolver_caminhos_canonicalizacao(vault_path)
    caminho_rev = Path(revisao_path)
    st.caption(f"Ficheiro monitorizado: `{caminho_rev.resolve()}`")

    if st.button("🔄 Atualizar lista de revisão"):
        st.rerun()

    if caminho_rev.exists():
        conteudo_rev = caminho_rev.read_text(encoding="utf-8").strip()
        if conteudo_rev:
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