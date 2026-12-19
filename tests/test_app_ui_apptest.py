"""Testes de integração da interface Streamlit usando `streamlit.testing.v1.AppTest`."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


def _preparar_fakes_comuns(monkeypatch, tmp_path: Path):
    import analyzer as analyzer_mod
    import extrator as extrator_mod
    import servicos as servicos_mod
    import vault_writer as vw_mod

    monkeypatch.setattr(servicos_mod, "resolver_catalogo_zotero", lambda: None)
    monkeypatch.setattr(
        servicos_mod,
        "resolver_caminho_historico",
        lambda _vp=None: tmp_path / "historico_processados.json",
    )
    monkeypatch.setattr(extrator_mod, "YouTubeExtractor", lambda: SimpleNamespace())
    monkeypatch.setattr(
        analyzer_mod,
        "VideoAnalyzer",
        lambda vault_path=None: SimpleNamespace(
            estado_pipeline=SimpleNamespace(carregar=lambda _d: None)
        ),
    )
    monkeypatch.setattr(vw_mod, "ObsidianVaultWriter", lambda *a, **kw: SimpleNamespace())
    return servicos_mod


def test_apptest_render_inicial_sem_excecoes(monkeypatch, tmp_path: Path):
    _preparar_fakes_comuns(monkeypatch, tmp_path)

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()

    assert not at.exception
    assert len(at.tabs) == 5
    titulos_tabs = [t.label for t in at.tabs]
    assert any("Processar Vídeos" in lbl for lbl in titulos_tabs)
    assert any("Coleções / Playlists" in lbl for lbl in titulos_tabs)


def test_apptest_processar_video_valido(monkeypatch, tmp_path: Path):
    servicos_mod = _preparar_fakes_comuns(monkeypatch, tmp_path)
    recebidos: list[str] = []

    def _fake_processar_um_video(**kwargs):
        recebidos.append(kwargs["url"])
        return True

    monkeypatch.setattr(servicos_mod, "processar_um_video", _fake_processar_um_video)

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception

    # Aponta o Vault da sidebar para tmp_path
    at.sidebar.text_input[0].set_value(str(tmp_path))
    at.text_area[0].set_value("https://www.youtube.com/watch?v=psLc-46GqY0")
    btn_video = next(b for b in at.button if "Iniciar Extração" in b.label)
    btn_video.click().run()

    assert not at.exception
    assert recebidos == ["https://www.youtube.com/watch?v=psLc-46GqY0"]
    assert any("1/1 vídeo integrado no Obsidian" in s.value for s in at.success)


def test_apptest_aba_colecoes_chama_processar_colecao(monkeypatch, tmp_path: Path):
    servicos_mod = _preparar_fakes_comuns(monkeypatch, tmp_path)
    capturado: dict[str, object] = {}

    def _fake_processar_colecao(url, extrator, analyzer, writer, **kwargs):
        capturado["url"] = url
        capturado.update(kwargs)
        return tmp_path / "Videos" / "SO2026" / "SO2026.md"

    monkeypatch.setattr(servicos_mod, "processar_colecao", _fake_processar_colecao)

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception

    at.sidebar.text_input[0].set_value(str(tmp_path))
    at.text_input(key="colecao_url_input").set_value(
        "https://www.youtube.com/playlist?list=PL123456"
    )
    at.selectbox(key="colecao_tipo").select("disciplina")
    at.text_input(key="colecao_codigo_pasta").set_value("SO2026")
    at.text_input(key="colecao_prefixo").set_value("Lição")
    at.button(key="colecao_iniciar_btn").click().run()

    assert not at.exception
    assert capturado["url"] == "https://www.youtube.com/playlist?list=PL123456"
    assert capturado["tipo_colecao"] == "disciplina"
    assert capturado["codigo_pasta"] == "SO2026"
    assert capturado["prefixo_item"] == "Lição"
    assert capturado["processar_videos"] is False
    assert capturado["profundidade_citacoes"] == 2
    assert any("MOC da coleção criado/atualizado em" in s.value for s in at.success)


def test_apptest_sidebar_atualizar_cadeias_citacoes(monkeypatch, tmp_path: Path):
    servicos_mod = _preparar_fakes_comuns(monkeypatch, tmp_path)
    chamada: dict[str, object] = {}

    def _fake_atualizar(vault_path=None, max_depth=None, writer=None):
        chamada["vault_path"] = vault_path
        chamada["max_depth"] = max_depth
        return {"analisadas": 5, "com_cadeia": 2, "atualizadas": 2}

    monkeypatch.setattr(servicos_mod, "atualizar_cadeias_citacoes", _fake_atualizar)

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception

    at.sidebar.text_input[0].set_value(str(tmp_path))
    at.number_input(key="profundidade_citacoes_input").set_value(3)
    at.button(key="atualizar_cadeias_sidebar_btn").click().run()

    assert not at.exception
    assert chamada == {"vault_path": str(tmp_path), "max_depth": 3}
    assert any("2 alterada(s)" in s.value for s in at.success)
