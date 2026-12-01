#lote_processamento.py

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Protocol


class EstadoPipelineProtocol(Protocol):
    """Contrato mínimo esperado de `analyzer.estado_pipeline`."""

    def carregar(self, payload: dict[str, Any]) -> Any: ...


@dataclass
class EstatisticasLote:
    """Contadores agregados de um lote de URLs."""

    total_validos: int = 0
    novos_integrados: int = 0
    ja_existentes: int = 0
    falhas: int = 0


@dataclass
class ResultadoItemLote:
    """Resultado classificado de um único URL processado."""

    url: str
    vid_id: str | None
    estado: str  # "integrado" | "degradado" | "ignorado" | "falha"
    mensagem_detalhe: str | None = None


@dataclass
class ResumoExecucaoLote:
    """Saída estruturada completa da execução de um lote."""

    stats: EstatisticasLote
    resultados: list[ResultadoItemLote] = field(default_factory=list)
    avisos_detalhes: list[str] = field(default_factory=list)
    erros_detalhes: list[str] = field(default_factory=list)

    @property
    def resumo_texto(self) -> str:
        return formatar_resumo_estatisticas(self.stats)


def classificar_resultado_video(
    url: str,
    vid_id: str | None,
    ok: bool,
    ja_existia: bool,
    estado_vid: Any = None,
) -> ResultadoItemLote:
    """Classifica o resultado de um vídeo alinhado com a lógica do pipeline."""
    if ok:
        if estado_vid and getattr(estado_vid, "degradado", False):
            return ResultadoItemLote(
                url=url,
                vid_id=vid_id,
                estado="degradado",
                mensagem_detalhe=f"⚡ `{url}`: Integrado com consolidação local (degradado).",
            )
        return ResultadoItemLote(
            url=url,
            vid_id=vid_id,
            estado="integrado",
            mensagem_detalhe=None,
        )

    if ja_existia:
        return ResultadoItemLote(
            url=url,
            vid_id=vid_id,
            estado="ignorado",
            mensagem_detalhe=f"⏭ `{url}`: Já integrado anteriormente no histórico (ignorado).",
        )

    msg_erro = getattr(estado_vid, "erro_ultimo_passo", None) if estado_vid else None
    detalhe = f"❌ `{url}`: {msg_erro}" if msg_erro else f"❌ `{url}`: Falha no processamento."
    return ResultadoItemLote(
        url=url,
        vid_id=vid_id,
        estado="falha",
        mensagem_detalhe=detalhe,
    )


def acumular_resultado(stats: EstatisticasLote, item: ResultadoItemLote) -> None:
    """Atualiza os contadores de `EstatisticasLote` de acordo com `item.estado`."""
    if item.estado in ("integrado", "degradado"):
        stats.novos_integrados += 1
    elif item.estado == "ignorado":
        stats.ja_existentes += 1
    elif item.estado == "falha":
        stats.falhas += 1


def _pl(n: int, singular: str, plural: str) -> str:
    return singular if n == 1 else plural


def formatar_resumo_estatisticas(stats: EstatisticasLote) -> str:
    """Formata o resumo de estatísticas em linha única para UI ou CLI."""
    v = stats.total_validos
    n = stats.novos_integrados
    e = stats.ja_existentes
    f = stats.falhas

    return (
        f"**Estatísticas:** **{v}** {_pl(v, 'URL válido', 'URLs válidos')} — "
        f"**{n}** {_pl(n, 'novo integrado', 'novos integrados')}, "
        f"**{e}** {_pl(e, 'já existia (ignorado)', 'já existiam (ignorados)')}, "
        f"**{f}** {_pl(f, 'com falha', 'com falha')}."
    )


def _carregar_estado_video(
    estado_pipeline: EstadoPipelineProtocol | None,
    vid_id: str | None,
) -> Any:
    if estado_pipeline is None or not vid_id:
        return None
    if hasattr(estado_pipeline, "carregar"):
        return estado_pipeline.carregar({"id": vid_id})
    return None


def executar_lote_videos(
    urls_validos: Iterable[str],
    *,
    forcar: bool = False,
    vault_path: Any = None,
    stats: EstatisticasLote | None = None,
    processar_fn: Callable[[str, bool], bool],
    extrair_id_fn: Callable[[str], str | None],
    resolver_hist_fn: Callable[[Any], Any],
    carregar_hist_fn: Callable[[Any], dict[str, Any]],
    estado_pipeline: EstadoPipelineProtocol | None = None,
    classificar_fn: Callable[
        [str, str | None, bool, bool, Any], ResultadoItemLote
    ] = classificar_resultado_video,
    acumular_fn: Callable[[EstatisticasLote, ResultadoItemLote], None] = acumular_resultado,
    on_inicio_item: Callable[[int, int, str], None] | None = None,
    on_fim_item: Callable[[int, int, ResultadoItemLote], None] | None = None,
) -> list[ResultadoItemLote]:
    """Executa o processamento de vários URLs e devolve a lista de resultados."""
    lista_urls = list(urls_validos)
    total = len(lista_urls)

    if stats is None:
        stats = EstatisticasLote(total_validos=total)
    elif stats.total_validos == 0 and total > 0:
        stats.total_validos = total

    caminho_hist = resolver_hist_fn(vault_path)
    historico = carregar_hist_fn(caminho_hist) or {}

    resultados: list[ResultadoItemLote] = []

    for idx, url in enumerate(lista_urls, 1):
        if on_inicio_item is not None:
            on_inicio_item(idx, total, url)

        ok = bool(processar_fn(url, forcar))
        vid_id = extrair_id_fn(url)
        estado_vid = _carregar_estado_video(estado_pipeline, vid_id)
        ja_existia = (not forcar) and bool(vid_id and vid_id in historico)

        item = classificar_fn(url, vid_id, ok, ja_existia, estado_vid)
        acumular_fn(stats, item)
        resultados.append(item)

        if on_fim_item is not None:
            on_fim_item(idx, total, item)

    return resultados


def executar_lote_com_resumo(
    urls_validos: Iterable[str],
    *,
    forcar: bool = False,
    vault_path: Any = None,
    processar_fn: Callable[[str, bool], bool],
    extrair_id_fn: Callable[[str], str | None],
    resolver_hist_fn: Callable[[Any], Any],
    carregar_hist_fn: Callable[[Any], dict[str, Any]],
    estado_pipeline: EstadoPipelineProtocol | None = None,
    on_inicio_item: Callable[[int, int, str], None] | None = None,
    on_fim_item: Callable[[int, int, ResultadoItemLote], None] | None = None,
) -> ResumoExecucaoLote:
    """Variante conveniente para o `app.py` obter estatísticas, avisos e erros estruturados."""
    lista_urls = list(urls_validos)
    stats = EstatisticasLote(total_validos=len(lista_urls))
    resultados = executar_lote_videos(
        lista_urls,
        forcar=forcar,
        vault_path=vault_path,
        stats=stats,
        processar_fn=processar_fn,
        extrair_id_fn=extrair_id_fn,
        resolver_hist_fn=resolver_hist_fn,
        carregar_hist_fn=carregar_hist_fn,
        estado_pipeline=estado_pipeline,
        on_inicio_item=on_inicio_item,
        on_fim_item=on_fim_item,
    )

    avisos_detalhes: list[str] = []
    erros_detalhes: list[str] = []

    for item in resultados:
        if item.estado in ("degradado", "ignorado") and item.mensagem_detalhe:
            avisos_detalhes.append(item.mensagem_detalhe)
        elif item.estado == "falha" and item.mensagem_detalhe:
            erros_detalhes.append(item.mensagem_detalhe)

    return ResumoExecucaoLote(
        stats=stats,
        resultados=resultados,
        avisos_detalhes=avisos_detalhes,
        erros_detalhes=erros_detalhes,
    )