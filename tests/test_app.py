"""Testes base de integração do histórico e propagação do cofre na UI multipágina."""

from __future__ import annotations

import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from main import _resolver_caminho_historico, carregar_historico

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_PATH = str(ROOT_DIR / "app.py")


def test_carregar_historico_exige_caminho():
    sig = inspect.signature(carregar_historico)
    assert "caminho_historico" in sig.parameters
    with pytest.raises(TypeError):
        carregar_historico()


def test_app_usa_vault_path_da_configuracao_em_todas_as_paginas(tmp_path: Path, monkeypatch):
    vault_custom = tmp_path / "VaultCustom"
    vault_custom.mkdir()

    hist_path = _resolver_caminho_historico(str(vault_custom))
    hist_path.parent.mkdir(parents=True, exist_ok=True)
    hist_path.write_text(
        '{"abc123def45": {"titulo": "Vídeo Teste", "canal": "Canal", "data_leitura": "2026-11-22"}}',
        encoding="utf-8",
    )

    chamadas_processar: list[dict] = []
    vault_passado_ao_analyzer: list[object] = []

    import analyzer as analyzer_mod
    import extrator as extrator_mod
    import servicos as servicos_mod
    import vault_writer as vw_mod

    monkeypatch.setattr(servicos_mod, "resolver_catalogo_zotero", lambda: None)
    monkeypatch.setattr(
        servicos_mod,
        "processar_um_video",
        lambda **kwargs: chamadas_processar.append(kwargs) or True,
    )
    monkeypatch.setattr(extrator_mod, "YouTubeExtractor", lambda: SimpleNamespace())

    def _fake_analyzer(vault_path=None, **kwargs):
        vault_passado_ao_analyzer.append(vault_path)
        return SimpleNamespace(estado_pipeline=SimpleNamespace(carregar=lambda _d: None))

    monkeypatch.setattr(analyzer_mod, "VideoAnalyzer", _fake_analyzer)
    monkeypatch.setattr(vw_mod, "ObsidianVaultWriter", lambda *a, **kw: SimpleNamespace())

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception

    # 1. Define o cofre customizado na página de Configuração
    at.switch_page("app_pages/configuracao.py").run()
    assert not at.exception
    at.text_input(key="cfg_vault_path_input").set_value(str(vault_custom)).run()
    assert not at.exception

    # 2. Volta à página de Vídeos e processa 1 URL
    at.switch_page("app_pages/videos.py").run()
    assert not at.exception
    at.text_area(key="videos_urls_input").set_value(
        "https://www.youtube.com/watch?v=abc123def45"
    )
    at.button(key="videos_iniciar_btn").click().run()
    assert not at.exception

    assert len(vault_passado_ao_analyzer) == 1
    assert str(vault_passado_ao_analyzer[0]) == str(vault_custom)
    assert len(chamadas_processar) == 1
    assert chamadas_processar[0]["vault_path"] == str(vault_custom)

    # 3. Confirma que a página Histórico lê o cofre customizado
    at.switch_page("app_pages/historico.py").run()
    assert not at.exception
    assert len(at.dataframe) == 1
    df = at.dataframe[0].value
    assert "abc123def45" in list(df["ID"])
