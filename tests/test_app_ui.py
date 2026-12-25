"""Testes funcionais das páginas de vídeos e coleções com AppTest."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT_DIR / "app.py")


def _preparar_ambiente(
    monkeypatch,
    tmp_path: Path,
    *,
    processar_fn,
    estados_por_id: dict[str, SimpleNamespace] | None = None,
    historico_inicial: dict | None = None,
):
    import analyzer as analyzer_mod
    import extrator as extrator_mod
    import servicos as servicos_mod
    import vault_writer as vw_mod

    estados = estados_por_id or {}
    hist_path = tmp_path / "historico_processados.json"
    hist_path.write_text(
        json.dumps(historico_inicial or {}, ensure_ascii=False),
        encoding="utf-8",
    )

    class _FakeEstadoPipeline:
        def carregar(self, payload):
            return estados.get(payload.get("id"))

    monkeypatch.setattr(servicos_mod, "resolver_catalogo_zotero", lambda: None)
    monkeypatch.setattr(servicos_mod, "resolver_caminho_historico", lambda _vp=None: hist_path)
    monkeypatch.setattr(servicos_mod, "processar_um_video", processar_fn)
    monkeypatch.setattr(extrator_mod, "YouTubeExtractor", lambda: SimpleNamespace())
    monkeypatch.setattr(
        analyzer_mod,
        "VideoAnalyzer",
        lambda vault_path=None, cache=None: SimpleNamespace(
            estado_pipeline=_FakeEstadoPipeline()
        ),
    )
    monkeypatch.setattr(vw_mod, "ObsidianVaultWriter", lambda *a, **kw: SimpleNamespace())
    return servicos_mod


def test_app_ui_sucesso_limpo_exibe_resumo_em_success(monkeypatch, tmp_path: Path):
    url = "https://www.youtube.com/watch?v=psLc-46GqY0"
    _preparar_ambiente(
        monkeypatch,
        tmp_path,
        processar_fn=lambda **kwargs: True,
        estados_por_id={"psLc-46GqY0": SimpleNamespace(degradado=False)},
    )

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.text_area(key="videos_urls_input").set_value(url)
    at.button(key="videos_iniciar_btn").click().run()

    assert not at.exception
    assert len(at.success) == 1
    assert "1/1 vídeo integrado no Obsidian" in at.success[0].value
    assert "**1** novo integrado, **0** já existiam (ignorados), **0** com falha" in at.success[0].value
    assert not any("ignorado" in m.value or "degradado" in m.value for m in at.info)
    assert not at.error


def test_app_ui_sucesso_multiplos_videos_concordancia_plural(monkeypatch, tmp_path: Path):
    urls = (
        "https://www.youtube.com/watch?v=vid00000001\n"
        "https://www.youtube.com/watch?v=vid00000002"
    )
    _preparar_ambiente(
        monkeypatch,
        tmp_path,
        processar_fn=lambda **kwargs: True,
        estados_por_id={
            "vid00000001": SimpleNamespace(degradado=False),
            "vid00000002": SimpleNamespace(degradado=False),
        },
    )

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.text_area(key="videos_urls_input").set_value(urls)
    at.button(key="videos_iniciar_btn").click().run()

    assert not at.exception
    assert len(at.success) == 1
    assert "2/2 vídeos integrados no Obsidian" in at.success[0].value
    assert "**2** novos integrados, **0** já existiam (ignorados), **0** com falha" in at.success[0].value


def test_app_ui_lote_misto_separa_info_e_error(monkeypatch, tmp_path: Path):
    u_novo = "https://www.youtube.com/watch?v=vid00000001"
    u_ja = "https://www.youtube.com/watch?v=vid00000002"
    u_err = "https://www.youtube.com/watch?v=vid00000003"

    def _fake_processar(url, **kwargs):
        return "vid00000001" in url

    _preparar_ambiente(
        monkeypatch,
        tmp_path,
        processar_fn=_fake_processar,
        historico_inicial={"vid00000002": {"titulo": "Já existia"}},
        estados_por_id={
            "vid00000001": SimpleNamespace(degradado=False),
            "vid00000003": SimpleNamespace(erro_ultimo_passo="Falha simulada"),
        },
    )

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.text_area(key="videos_urls_input").set_value("\n".join([u_novo, u_ja, u_err]))
    at.button(key="videos_iniciar_btn").click().run()

    assert not at.exception
    assert len(at.warning) == 1
    assert "**1** novo integrado, **1** já existia (ignorado), **1** com falha" in at.warning[0].value
    assert any("vid00000002" in m.value and "ignorado" in m.value for m in at.info)
    assert any("vid00000003" in m.value and "Falha simulada" in m.value for m in at.error)


def test_app_ui_sem_urls_validos_emite_warning(monkeypatch, tmp_path: Path):
    chamou_processar = False

    def _fake_processar(**kwargs):
        nonlocal chamou_processar
        chamou_processar = True
        return False

    _preparar_ambiente(monkeypatch, tmp_path, processar_fn=_fake_processar)

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.text_area(key="videos_urls_input").set_value("# apenas comentário\n   ")
    at.button(key="videos_iniciar_btn").click().run()

    assert not at.exception
    assert not chamou_processar
    assert any("Introduza pelo menos um URL do YouTube válido." in w.value for w in at.warning)


def test_app_ui_processar_colecao_chama_pipeline(monkeypatch, tmp_path: Path):
    recebido: dict[str, object] = {}
    servicos_mod = _preparar_ambiente(
        monkeypatch,
        tmp_path,
        processar_fn=lambda **kwargs: False,
    )

    def _fake_processar_colecao(url, extrator, analyzer, writer, **kwargs):
        recebido["url"] = url
        recebido.update(kwargs)
        return tmp_path / "Videos" / "PL123456" / "PL123456.md"

    monkeypatch.setattr(servicos_mod, "processar_colecao", _fake_processar_colecao)

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.switch_page("app_pages/colecoes.py").run()
    assert not at.exception

    at.text_input(key="colecao_url_input").set_value(
        "https://www.youtube.com/playlist?list=PL123456"
    )
    at.button(key="colecao_iniciar_btn").click().run()

    assert not at.exception
    assert recebido["url"] == "https://www.youtube.com/playlist?list=PL123456"
    assert recebido["tipo_colecao"] == "playlist"
    assert recebido["processar_videos"] is False
    assert any("MOC da coleção criado/atualizado em" in s.value for s in at.success)
