"""Testes da abertura e pré-visualização de notas na página Histórico."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

import ui_shared


def test_resolver_caminho_nota_e_uri_obsidian(tmp_path: Path):
    nota_rel = tmp_path / "Videos" / "Minha Nota.md"
    nota_rel.parent.mkdir(parents=True)
    nota_rel.write_text("# Título\nConteúdo", encoding="utf-8")

    # Caminho relativo ao cofre
    resolvido_rel = ui_shared.resolver_caminho_nota_historico("Videos/Minha Nota.md", tmp_path)
    assert resolvido_rel == nota_rel

    # Caminho absoluto
    resolvido_abs = ui_shared.resolver_caminho_nota_historico(str(nota_rel), tmp_path)
    assert resolvido_abs == nota_rel

    # Valores vazios / placeholder
    assert ui_shared.resolver_caminho_nota_historico("-", tmp_path) is None
    assert ui_shared.resolver_caminho_nota_historico("", tmp_path) is None

    # URI Obsidian codificado
    uri = ui_shared.construir_uri_obsidian(nota_rel)
    assert uri.startswith("obsidian://open?path=")
    assert "Minha%20Nota.md" in uri


def test_abrir_nota_no_obsidian_chama_startfile_ou_reporta_ausencia(monkeypatch, tmp_path: Path):
    nota = tmp_path / "Nota.md"
    nota.write_text("# Olá", encoding="utf-8")

    abertos: list[str] = []
    if hasattr(os, "startfile"):
        monkeypatch.setattr(os, "startfile", lambda uri: abertos.append(uri))
    else:
        monkeypatch.setattr(ui_shared.webbrowser, "open", lambda uri: abertos.append(uri))

    ok, msg = ui_shared.abrir_nota_no_obsidian(nota)
    assert ok is True
    assert "Nota.md" in msg
    assert len(abertos) == 1
    assert abertos[0].startswith("obsidian://open?path=")

    ok_miss, msg_miss = ui_shared.abrir_nota_no_obsidian(tmp_path / "nao_existe.md")
    assert ok_miss is False
    assert "não encontrado" in msg_miss

    ok_none, msg_none = ui_shared.abrir_nota_no_obsidian(None)
    assert ok_none is False
    assert "não tem caminho" in msg_none


def test_apptest_historico_renderiza_com_botao_e_selecao_sem_erros(monkeypatch, tmp_path: Path):
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    import servicos as servicos_mod

    nota = tmp_path / "Videos" / "Video Teste.md"
    nota.parent.mkdir(parents=True)
    nota.write_text("# Video Teste\n\nResumo de teste.", encoding="utf-8")

    hist_path = tmp_path / "historico_processados.json"
    hist_path.write_text(
        json.dumps(
            {
                "abc12345678": {
                    "titulo": "Video Teste",
                    "canal": "Canal Exemplo",
                    "data_leitura": "2026-12-28",
                    "tipo": "video",
                    "nota": str(nota),
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(servicos_mod, "resolver_catalogo_zotero", lambda: None)
    monkeypatch.setattr(servicos_mod, "resolver_caminho_historico", lambda _vp=None: hist_path)

    app_path = str(Path(__file__).resolve().parent.parent / "app.py")
    at = AppTest.from_file(app_path, default_timeout=15)
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.switch_page("app_pages/historico.py").run()

    assert not at.exception
    assert len(at.dataframe) == 1
    assert any("1 de 1 registo(s)" in c.value for c in at.caption)

    # Simula a seleção de pré-visualização e valida o conteúdo + botão Fechar
    at.session_state["historico_preview_id"] = "abc12345678"
    at.run()
    assert not at.exception
    assert any("Resumo de teste." in m.value for m in at.markdown)
    at.button(key="historico_preview_fechar").click().run()
    assert not at.exception
    assert "historico_preview_id" not in at.session_state
