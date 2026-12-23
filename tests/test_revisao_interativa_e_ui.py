from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from canonicalizer import (
    ItemRevisao,
    ler_itens_revisao,
    remover_item_revisao,
    resolver_item_revisao,
)

AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")


def test_ler_e_aprovar_item_revisao_grava_alias_e_decisao(tmp_path: Path):
    aliases_path = tmp_path / "aliases.yaml"
    decisoes_path = tmp_path / "decisoes.jsonl"
    revisao_path = tmp_path / "revisao.md"
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **pessoa**: `Andrew Karpathy` → `Andrej Karpathy` (score 88, método fuzzy)\n"
        "- **artefacto**: `GPT 4o` → `GPT-4o` (score 91, método fuzzy)\n",
        encoding="utf-8",
    )

    itens = ler_itens_revisao(revisao_path)
    assert len(itens) == 2
    assert itens[0].tipo == "pessoa"
    assert itens[0].raw == "Andrew Karpathy"
    assert itens[0].canonical == "Andrej Karpathy"
    assert itens[0].score == 88

    ok = resolver_item_revisao(
        aliases_path, decisoes_path, revisao_path, itens[0], acao="aprovar"
    )
    assert ok is True

    aliases = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
    assert "Andrew Karpathy" in aliases["pessoa"]["Andrej Karpathy"]

    decisoes = [
        json.loads(l)
        for l in decisoes_path.read_text(encoding="utf-8").splitlines()
        if l.strip()
    ]
    assert any(
        d["raw"] == "Andrew Karpathy"
        and d["canonical"] == "Andrej Karpathy"
        and d["metodo"] == "revisao_manual"
        for d in decisoes
    )

    restantes = ler_itens_revisao(revisao_path)
    assert len(restantes) == 1
    assert restantes[0].raw == "GPT 4o"


def test_rejeitar_item_revisao_regista_como_canonico_proprio_e_limpa_revisao(tmp_path: Path):
    aliases_path = tmp_path / "aliases.yaml"
    decisoes_path = tmp_path / "decisoes.jsonl"
    revisao_path = tmp_path / "revisao.md"
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **pessoa**: `John Smith` → `Jon Smith` (score 89, método fuzzy)\n",
        encoding="utf-8",
    )

    itens = ler_itens_revisao(revisao_path)
    assert len(itens) == 1

    ok = resolver_item_revisao(
        aliases_path, decisoes_path, revisao_path, itens[0], acao="rejeitar"
    )
    assert ok is True

    aliases = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
    assert "John Smith" in aliases["pessoa"]
    assert aliases["pessoa"]["John Smith"] == []
    assert revisao_path.read_text(encoding="utf-8").strip() == ""


def test_apptest_revisao_interativa_aprovar_fusao(monkeypatch, tmp_path: Path):
    import analyzer as analyzer_mod
    import extrator as extrator_mod
    import servicos as servicos_mod
    import vault_writer as vw_mod

    canon_dir = tmp_path / ".canonicalizacao"
    canon_dir.mkdir(parents=True)
    revisao_path = canon_dir / "revisao.md"
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **pessoa**: `Yann LeCunn` → `Yann LeCun` (score 90, método fuzzy)\n",
        encoding="utf-8",
    )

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

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    assert not at.exception

    at.sidebar.text_input[0].set_value(str(tmp_path)).run()
    assert not at.exception

    btn_aprovar = next(b for b in at.button if "Aprovar fusão" in b.label)
    btn_aprovar.click().run()

    assert not at.exception
    assert ler_itens_revisao(revisao_path) == []
    aliases = yaml.safe_load((canon_dir / "aliases.yaml").read_text(encoding="utf-8"))
    assert "Yann LeCunn" in aliases["pessoa"]["Yann LeCun"]


def test_apptest_persiste_ultimo_resultado_em_session_state_e_limpa(
    monkeypatch, tmp_path: Path
):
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
    monkeypatch.setattr(servicos_mod, "processar_um_video", lambda **_kw: True)

    at = AppTest.from_file(APP_PATH, default_timeout=15)
    at.run()
    at.sidebar.text_input[0].set_value(str(tmp_path))
    at.text_area[0].set_value("https://www.youtube.com/watch?v=psLc-46GqY0")
    next(b for b in at.button if "Iniciar Extração" in b.label).click().run()
    assert not at.exception

    # Num novo rerun sem clicar em Iniciar, o resultado persiste via session_state
    at.run()
    assert not at.exception
    assert any("1/1 vídeo integrado no Obsidian" in s.value for s in at.success)

    # Ao clicar em Limpar resultado, o resumo é removido
    at.button(key="limpar_resultado_videos_btn").click().run()
    assert not at.exception
    assert "ultimo_resultado_videos" not in at.session_state
