"""Testes de observabilidade do EstadoPipeline (cache, serviços, CLI e Streamlit)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import main as main_mod
import servicos
from cache_local import CacheLocalLLM, GestorEstadoPipeline


def _popular_estados_exemplo(vault_path: Path) -> None:
    cache = CacheLocalLLM(vault_path=vault_path, ativo=True, apenas_leitura=False)
    gestor = GestorEstadoPipeline(cache)

    # 1. Concluído normal
    dados_ok = {"id": "vid_ok_0001", "titulo": "Vídeo Concluído"}
    est_ok = gestor.carregar(dados_ok)
    gestor.guardar(
        dados_ok,
        est_ok,
        passo_concluido="escrever_nota",
        concluido=True,
        degradado=False,
    )

    # 2. Concluído degradado
    dados_deg = {"id": "vid_deg_002", "titulo": "Vídeo Degradado"}
    est_deg = gestor.carregar(dados_deg)
    gestor.guardar(
        dados_deg,
        est_deg,
        passo_concluido="analisar",
        proximo_passo="escrever_nota",
    )
    gestor.guardar(
        dados_deg,
        est_deg,
        passo_concluido="escrever_nota",
        concluido=True,
        degradado=True,
    )

    # 3. Falhado a meio com erro
    dados_err = {"id": "vid_err_003", "titulo": "Vídeo Interrompido"}
    est_err = gestor.carregar(dados_err)
    gestor.guardar(
        dados_err,
        est_err,
        passo_concluido="scout",
        proximo_passo="analisar",
        concluido=False,
        erro="Quota da API Gemini esgotada (429)",
    )


def test_listar_e_resumir_estados_pipeline(tmp_path: Path):
    _popular_estados_exemplo(tmp_path)

    todos = servicos.listar_estados_pipeline(tmp_path)
    assert len(todos) == 3
    ids = {e.video_id for e in todos}
    assert ids == {"vid_ok_0001", "vid_deg_002", "vid_err_003"}

    resumo = servicos.resumir_estados_pipeline(todos)
    assert resumo == {
        "total": 3,
        "concluidos": 1,
        "degradados": 1,
        "com_erro": 1,
        "incompletos": 0,
        "problemas": 2,
    }

    problemas = servicos.listar_estados_pipeline(tmp_path, apenas_problemas=True)
    assert {e.video_id for e in problemas} == {"vid_deg_002", "vid_err_003"}

    por_id = {e.video_id: e for e in todos}
    assert servicos.classificar_estado_pipeline(por_id["vid_ok_0001"]) == "✅ Concluído"
    assert servicos.classificar_estado_pipeline(por_id["vid_deg_002"]) == "⚡ Degradado"
    assert servicos.classificar_estado_pipeline(por_id["vid_err_003"]) == "❌ Erro"
    assert servicos.classificar_estado_pipeline(None) == "—"


def test_cli_estado_pipeline_e_apenas_problemas(monkeypatch, tmp_path: Path, capsys):
    _popular_estados_exemplo(tmp_path)

    monkeypatch.setattr(
        sys,
        "argv",
        ["main.py", "--vault", str(tmp_path), "--estado-pipeline"],
    )
    main_mod.main()
    out = capsys.readouterr().out
    assert "Total: 3" in out
    assert "Vídeo Concluído" in out
    assert "Vídeo Degradado" in out
    assert "Vídeo Interrompido" in out
    assert "Quota da API Gemini esgotada (429)" in out

    monkeypatch.setattr(
        sys,
        "argv",
        ["main.py", "--vault", str(tmp_path), "--estado-pipeline", "--apenas-problemas"],
    )
    main_mod.main()
    out_prob = capsys.readouterr().out
    assert "Vídeo Concluído" not in out_prob
    assert "Vídeo Degradado" in out_prob
    assert "Vídeo Interrompido" in out_prob


def test_apptest_historico_vista_estado_pipeline(monkeypatch, tmp_path: Path):
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    _popular_estados_exemplo(tmp_path)

    hist_path = tmp_path / "historico_processados.json"
    hist_path.write_text(json.dumps({}), encoding="utf-8")

    monkeypatch.setattr(servicos, "resolver_catalogo_zotero", lambda: None)
    monkeypatch.setattr(servicos, "resolver_caminho_historico", lambda _vp=None: hist_path)

    app_path = str(Path(__file__).resolve().parent.parent / "app.py")
    at = AppTest.from_file(app_path, default_timeout=30)
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.switch_page("app_pages/historico.py").run()

    assert not at.exception

    # Alternar para a vista "Estado do pipeline"
    at.session_state["historico_vista_control"] = "Estado do pipeline"
    at.run()

    assert not at.exception
    assert len(at.metric) == 4
    assert len(at.dataframe) == 1
    assert any("3 de 3 estado(s) do pipeline" in c.value for c in at.caption)
