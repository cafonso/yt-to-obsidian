#tests/test_estatisticas_lote.py

from types import SimpleNamespace
import pytest




from lote_processamento import (
    EstatisticasLote,
    acumular_resultado,
    classificar_resultado_video,
    executar_lote_videos,
    formatar_resumo_estatisticas,
)


class _EstadoPipelineFake:
    def __init__(self, estados_por_id: dict[str, SimpleNamespace]):
        self._estados = estados_por_id

    def carregar(self, payload: dict):
        vid_id = payload.get("id")
        return self._estados.get(vid_id)


def test_classifica_video_novo_sem_degradacao():
    url = "https://www.youtube.com/watch?v=abc12345678"
    item = classificar_resultado_video(
        url=url,
        vid_id="abc12345678",
        ok=True,
        ja_existia=False,
        estado_vid=SimpleNamespace(degradado=False),
    )

    assert item.estado == "integrado"
    assert item.mensagem_detalhe is None


def test_classifica_video_novo_em_modo_degradado():
    url = "https://www.youtube.com/watch?v=abc12345678"
    item = classificar_resultado_video(
        url=url,
        vid_id="abc12345678",
        ok=True,
        ja_existia=False,
        estado_vid=SimpleNamespace(degradado=True),
    )

    assert item.estado == "degradado"
    assert item.mensagem_detalhe == f"⚡ `{url}`: Integrado com consolidação local (degradado)."


def test_classifica_video_ja_existente_como_ignorado_quando_nao_forca():
    url = "https://www.youtube.com/watch?v=abc12345678"
    item = classificar_resultado_video(
        url=url,
        vid_id="abc12345678",
        ok=False,
        ja_existia=True,
        estado_vid=None,
    )

    assert item.estado == "ignorado"
    assert (
        item.mensagem_detalhe
        == f"⏭ `{url}`: Já integrado anteriormente no histórico (ignorado)."
    )


def test_classifica_video_ja_existente_como_integrado_quando_forca():
    url = "https://www.youtube.com/watch?v=abc12345678"
    item = classificar_resultado_video(
        url=url,
        vid_id="abc12345678",
        ok=True,
        ja_existia=False,
        estado_vid=SimpleNamespace(degradado=False),
    )

    assert item.estado == "integrado"
    assert item.mensagem_detalhe is None


def test_classifica_falha_com_erro_ultimo_passo_e_fallback():
    url_com_erro = "https://www.youtube.com/watch?v=err00000001"
    item_com_erro = classificar_resultado_video(
        url=url_com_erro,
        vid_id="err00000001",
        ok=False,
        ja_existia=False,
        estado_vid=SimpleNamespace(erro_ultimo_passo="Timeout na transcrição"),
    )
    assert item_com_erro.estado == "falha"
    assert item_com_erro.mensagem_detalhe == f"❌ `{url_com_erro}`: Timeout na transcrição"

    url_sem_erro = "https://www.youtube.com/watch?v=err00000002"
    item_sem_erro = classificar_resultado_video(
        url=url_sem_erro,
        vid_id="err00000002",
        ok=False,
        ja_existia=False,
        estado_vid=None,
    )
    assert item_sem_erro.estado == "falha"
    assert item_sem_erro.mensagem_detalhe == f"❌ `{url_sem_erro}`: Falha no processamento."


def test_executar_lote_misto_contabiliza_novos_ignorados_e_falhas():
    urls = [
        "https://www.youtube.com/watch?v=vid_novo_001",
        "https://www.youtube.com/watch?v=vid_ja_0002",
        "https://www.youtube.com/watch?v=vid_erro_03",
    ]
    ids_por_url = {
        urls[0]: "vid_novo_001",
        urls[1]: "vid_ja_0002",
        urls[2]: "vid_erro_03",
    }
    historico_existente = {"vid_ja_0002": {"titulo": "Vídeo já existente"}}
    estados_fake = _EstadoPipelineFake(
        {
            "vid_novo_001": SimpleNamespace(degradado=False),
            "vid_erro_03": SimpleNamespace(erro_ultimo_passo="Falha na API"),
        }
    )

    chamadas_processar = []
    eventos_progresso = []

    def fake_processar(url: str, forcar: bool) -> bool:
        chamadas_processar.append((url, forcar))
        vid_id = ids_por_url[url]
        if vid_id == "vid_novo_001":
            return True
        return False

    stats = EstatisticasLote(total_validos=len(urls))
    resultados = executar_lote_videos(
        urls_validos=urls,
        forcar=False,
        vault_path="D:/vault_teste",
        stats=stats,
        processar_fn=fake_processar,
        extrair_id_fn=lambda u: ids_por_url[u],
        resolver_hist_fn=lambda _vp: "hist.json",
        carregar_hist_fn=lambda _path: historico_existente,
        estado_pipeline=estados_fake,
        acumular_fn=acumular_resultado,
        classificar_fn=classificar_resultado_video,
        on_inicio_item=lambda idx, total, url: eventos_progresso.append(("inicio", idx, total, url)),
        on_fim_item=lambda idx, total, item: eventos_progresso.append(("fim", idx, total, item.estado)),
    )

    assert len(chamadas_processar) == 3
    assert stats.total_validos == 3
    assert stats.novos_integrados == 1
    assert stats.ja_existentes == 1
    assert stats.falhas == 1

    resumo = formatar_resumo_estatisticas(stats)
    assert (
        resumo
        == "**Estatísticas:** **3** URLs válidos — **1** novo integrado, **1** já existia (ignorado), **1** com falha."
    )
    assert [r.estado for r in resultados] == ["integrado", "ignorado", "falha"]
    assert len(eventos_progresso) == 6
    


@pytest.mark.parametrize(
    ("stats", "esperado"),
    [
        (
            EstatisticasLote(total_validos=0, novos_integrados=0, ja_existentes=0, falhas=0),
            "**Estatísticas:** **0** URLs válidos — **0** novos integrados, **0** já existiam (ignorados), **0** com falha.",
        ),
        (
            EstatisticasLote(total_validos=1, novos_integrados=1, ja_existentes=1, falhas=1),
            "**Estatísticas:** **1** URL válido — **1** novo integrado, **1** já existia (ignorado), **1** com falha.",
        ),
        (
            EstatisticasLote(total_validos=2, novos_integrados=3, ja_existentes=2, falhas=4),
            "**Estatísticas:** **2** URLs válidos — **3** novos integrados, **2** já existiam (ignorados), **4** com falha.",
        ),
    ],
)
def test_formatar_resumo_estatisticas_concordancia(stats, esperado):
    assert formatar_resumo_estatisticas(stats) == esperado