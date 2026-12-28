from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from canonicalizer import (
    Canonicalizer,
    atualizar_observacao_canonico,
    ler_entradas_canonicas,
    ler_historico_observacoes,
    ler_itens_revisao,
    resolver_item_revisao,
    separar_e_corrigir_item_revisao,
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
        json.loads(linha)
        for linha in decisoes_path.read_text(encoding="utf-8").splitlines()
        if linha.strip()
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
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    assert not at.exception

    at.switch_page("app_pages/manutencao.py")
    at.session_state["manutencao_tarefa_segmented"] = "revisao"
    at.run()
    assert not at.exception

    btn_aprovar = next(b for b in at.button if b.label == "Aprovar")
    btn_aprovar.click().run()

    assert not at.exception
    assert ler_itens_revisao(revisao_path) == []
    # Após a decisão, o seletor continua na tarefa de revisão (valor estável).
    assert at.session_state["manutencao_tarefa_segmented"] == "revisao"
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
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.text_area(key="videos_urls_input").set_value("https://www.youtube.com/watch?v=psLc-46GqY0")
    at.button(key="videos_iniciar_btn").click().run()
    assert not at.exception

    # Num novo rerun sem clicar em Iniciar, o resultado persiste via session_state
    at.run()
    assert not at.exception
    assert any("1/1 vídeo integrado no Obsidian" in s.value for s in at.success)

    # Ao clicar em Limpar resultado, o resumo é removido
    at.button(key="limpar_resultado_videos_btn").click().run()
    assert not at.exception
    assert "ultimo_resultado_videos" not in at.session_state


def test_inverter_item_revisao_promove_raw_migra_aliases_e_atualiza_pendentes(tmp_path: Path):
    aliases_path = tmp_path / "aliases.yaml"
    decisoes_path = tmp_path / "decisoes.jsonl"
    revisao_path = tmp_path / "revisao.md"

    aliases_path.write_text(
        yaml.safe_dump(
            {
                "tema": {
                    "Supervised Fine-Tuning (Ajuste Fino Supervisionado)": ["SFT"],
                    "Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)": [],
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **tema**: `Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)` → `Supervised Fine-Tuning (Ajuste Fino Supervisionado)` (score 87, método fuzzy)\n"
        "- **tema**: `Fine-Tuning Supervisionado` → `Supervised Fine-Tuning (Ajuste Fino Supervisionado)` (score 86, método fuzzy)\n",
        encoding="utf-8",
    )

    itens = ler_itens_revisao(revisao_path)
    assert len(itens) == 2

    ok = resolver_item_revisao(
        aliases_path, decisoes_path, revisao_path, itens[0], acao="inverter"
    )
    assert ok is True

    aliases = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
    temas = aliases["tema"]
    assert "Supervised Fine-Tuning (Ajuste Fino Supervisionado)" not in temas
    assert "Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)" in temas
    aliases_promovido = temas["Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)"]
    assert "Supervised Fine-Tuning (Ajuste Fino Supervisionado)" in aliases_promovido
    assert "SFT" in aliases_promovido

    decisoes = [
        json.loads(linha)
        for linha in decisoes_path.read_text(encoding="utf-8").splitlines()
        if linha.strip()
    ]
    assert any(
        d["raw"] == "Supervised Fine-Tuning (Ajuste Fino Supervisionado)"
        and d["canonical"] == "Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)"
        and d["metodo"] == "revisao_manual_invertida"
        for d in decisoes
    )

    restantes = ler_itens_revisao(revisao_path)
    assert len(restantes) == 1
    assert restantes[0].raw == "Fine-Tuning Supervisionado"
    assert restantes[0].canonical == "Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)"


def test_personalizar_item_revisao_funde_ambos_no_canonico_escolhido(tmp_path: Path):
    aliases_path = tmp_path / "aliases.yaml"
    decisoes_path = tmp_path / "decisoes.jsonl"
    revisao_path = tmp_path / "revisao.md"

    aliases_path.write_text(
        yaml.safe_dump(
            {
                "tema": {
                    "Supervised Fine-Tuning (Ajuste Fino Supervisionado)": ["SFT"],
                    "Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)": [],
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **tema**: `Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)` → `Supervised Fine-Tuning (Ajuste Fino Supervisionado)` (score 87, método fuzzy)\n",
        encoding="utf-8",
    )

    itens = ler_itens_revisao(revisao_path)
    alvo = "Supervised Fine-Tuning - SFT (Ajuste Fino Supervisionado)"
    ok = resolver_item_revisao(
        aliases_path,
        decisoes_path,
        revisao_path,
        itens[0],
        acao="personalizar",
        canonico_personalizado=alvo,
    )
    assert ok is True

    aliases = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
    temas = aliases["tema"]
    assert list(temas.keys()) == [alvo]
    assert "Supervised Fine-Tuning (Ajuste Fino Supervisionado)" in temas[alvo]
    assert "SFT" in temas[alvo]
    assert ler_itens_revisao(revisao_path) == []


def test_aprovar_remove_chave_duplicada_do_raw_em_aliases(tmp_path: Path):
    aliases_path = tmp_path / "aliases.yaml"
    decisoes_path = tmp_path / "decisoes.jsonl"
    revisao_path = tmp_path / "revisao.md"

    aliases_path.write_text(
        yaml.safe_dump(
            {
                "pessoa": {
                    "Andrej Karpathy": [],
                    "Andrew Karpathy": ["A. Karpathy"],
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **pessoa**: `Andrew Karpathy` → `Andrej Karpathy` (score 88, método fuzzy)\n",
        encoding="utf-8",
    )

    itens = ler_itens_revisao(revisao_path)
    assert resolver_item_revisao(
        aliases_path, decisoes_path, revisao_path, itens[0], acao="aprovar"
    ) is True

    aliases = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
    assert "Andrew Karpathy" not in aliases["pessoa"]
    assert "Andrew Karpathy" in aliases["pessoa"]["Andrej Karpathy"]
    assert "A. Karpathy" in aliases["pessoa"]["Andrej Karpathy"]


def test_apptest_revisao_interativa_inverter_fusao(monkeypatch, tmp_path: Path):
    import analyzer as analyzer_mod
    import extrator as extrator_mod
    import servicos as servicos_mod
    import vault_writer as vw_mod

    canon_dir = tmp_path / ".canonicalizacao"
    canon_dir.mkdir(parents=True)
    revisao_path = canon_dir / "revisao.md"
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **tema**: `Machine Learning (Aprendizagem Automática)` → `Machine Learning (Aprendizado de Máquina)` (score 88, método fuzzy)\n",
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
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    assert not at.exception

    at.switch_page("app_pages/manutencao.py")
    at.session_state["manutencao_tarefa_segmented"] = "revisao"
    at.run()
    assert not at.exception

    btn_inverter = next(b for b in at.button if b.label == "Inverter")
    btn_inverter.click().run()

    assert not at.exception
    assert ler_itens_revisao(revisao_path) == []
    aliases = yaml.safe_load((canon_dir / "aliases.yaml").read_text(encoding="utf-8"))
    assert (
        "Machine Learning (Aprendizado de Máquina)"
        in aliases["tema"]["Machine Learning (Aprendizagem Automática)"]
    )
    assert "Machine Learning (Aprendizado de Máquina)" not in aliases["tema"]


def test_observacoes_em_revisao_migracao_edicao_e_historico(tmp_path: Path):
    aliases_path = tmp_path / "aliases.yaml"
    decisoes_path = tmp_path / "decisoes.jsonl"
    revisao_path = tmp_path / "revisao.md"

    aliases_path.write_text(
        yaml.safe_dump(
            {
                "tema": {
                    "Supervised Fine-Tuning (Ajuste Fino Supervisionado)": {
                        "aliases": ["SFT"],
                        "observacao": "Nota antiga do canónico anterior",
                    }
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **tema**: `Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)` → `Supervised Fine-Tuning (Ajuste Fino Supervisionado)` (score 87, método fuzzy)\n",
        encoding="utf-8",
    )

    itens = ler_itens_revisao(revisao_path)
    ok = resolver_item_revisao(
        aliases_path,
        decisoes_path,
        revisao_path,
        itens[0],
        acao="inverter",
        observacao="Norma preferida: Designação - SIGLA (PT-PT)",
    )
    assert ok is True

    # Verifica persistência estruturada em aliases.yaml e resolução determinística
    aliases_raw = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
    entrada_raw = aliases_raw["tema"]["Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)"]
    assert isinstance(entrada_raw, dict)
    assert "SFT" in entrada_raw["aliases"]
    assert "Supervised Fine-Tuning (Ajuste Fino Supervisionado)" in entrada_raw["aliases"]
    assert "Nota antiga do canónico anterior" in entrada_raw["observacao"]
    assert "Norma preferida: Designação - SIGLA (PT-PT)" in entrada_raw["observacao"]

    # Recarrega Canonicalizer e garante que o alias ainda resolve
    canon = Canonicalizer(
        aliases_path=aliases_path,
        decisoes_path=decisoes_path,
        revisao_path=revisao_path,
        aprender_aliases=False,
        escrever_revisao=False,
        escrever_decisoes=False,
    )
    assert canon.canonicalizar_strings("tema", ["SFT"]) == [
        "Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)"
    ]

    # Consulta via ler_entradas_canonicas e ler_historico_observacoes
    entradas = ler_entradas_canonicas(aliases_path)
    assert len(entradas) == 1
    assert "Norma preferida" in entradas[0].observacao

    hist = ler_historico_observacoes(decisoes_path)
    assert len(hist) == 1
    assert hist[0]["observacao"] == "Norma preferida: Designação - SIGLA (PT-PT)"

    # Atualiza observação manualmente e depois limpa (reverte para lista simples)
    assert (
        atualizar_observacao_canonico(
            aliases_path,
            decisoes_path,
            "tema",
            "Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)",
            "Observação revista",
        )
        is True
    )
    assert ler_entradas_canonicas(aliases_path)[0].observacao == "Observação revista"

    assert (
        atualizar_observacao_canonico(
            aliases_path,
            decisoes_path,
            "tema",
            "Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)",
            "",
        )
        is True
    )
    aliases_limpo = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
    assert isinstance(
        aliases_limpo["tema"]["Supervised Fine-Tuning - SFT (Ajuste fino supervisionado)"], list
    )


def test_apptest_revisao_com_observacao_e_consulta_canonicos(monkeypatch, tmp_path: Path):
    import analyzer as analyzer_mod
    import extrator as extrator_mod
    import servicos as servicos_mod
    import vault_writer as vw_mod

    canon_dir = tmp_path / ".canonicalizacao"
    canon_dir.mkdir(parents=True)
    revisao_path = canon_dir / "revisao.md"
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **tema**: `Machine Learning (Aprendizagem Automática)` → `Machine Learning (Aprendizado de Máquina)` (score 88, método fuzzy)\n",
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
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    assert not at.exception

    at.switch_page("app_pages/manutencao.py")
    at.session_state["manutencao_tarefa_segmented"] = "revisao"
    at.run()
    assert not at.exception

    obs_input = next(t for t in at.text_input if t.key and t.key.startswith("rev_obs_"))
    obs_input.set_value("Adotar versão PT-PT em vez de PT-BR")
    btn_inverter = next(b for b in at.button if b.label == "Inverter")
    btn_inverter.click().run()
    assert not at.exception

    # Muda para a vista de Canónicos e observações e confirma que a nota aparece
    at.session_state["revisao_entidades_vista_segmented"] = "canonicos"
    at.run()
    assert not at.exception
    assert any("Adotar versão PT-PT em vez de PT-BR" in m.value for m in at.markdown)


def test_separar_e_corrigir_ambos_termos_com_observacoes_e_aliases(tmp_path: Path):
    aliases_path = tmp_path / "aliases.yaml"
    decisoes_path = tmp_path / "decisoes.jsonl"
    revisao_path = tmp_path / "revisao.md"

    aliases_path.write_text(
        yaml.safe_dump(
            {
                "tema": {
                    "Reinforcement Learning (Aprendizado por Reforço)": ["RL"],
                    "Reinforcement Learning from Human Feedback (Aprendizado por Reforço)": [],
                }
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **tema**: `Reinforcement Learning from Human Feedback (Aprendizado por Reforço)` → `Reinforcement Learning (Aprendizado por Reforço)` (score 86, método fuzzy)\n"
        "- **tema**: `Aprendizagem por Reforço` → `Reinforcement Learning (Aprendizado por Reforço)` (score 85, método fuzzy)\n",
        encoding="utf-8",
    )

    itens = ler_itens_revisao(revisao_path)
    ok = separar_e_corrigir_item_revisao(
        aliases_path,
        decisoes_path,
        revisao_path,
        itens[0],
        novo_canonico_raw="Reinforcement Learning from Human Feedback - RLHF (Aprendizagem por Reforço com Feedback Humano)",
        novo_canonico_existente="Reinforcement Learning - RL (Aprendizagem por Reforço)",
        observacao_raw="Conceito específico RLHF em PT-PT",
        observacao_existente="Conceito geral RL em PT-PT",
    )
    assert ok is True

    aliases = yaml.safe_load(aliases_path.read_text(encoding="utf-8"))
    temas = aliases["tema"]
    assert "Reinforcement Learning (Aprendizado por Reforço)" not in temas
    assert "Reinforcement Learning from Human Feedback (Aprendizado por Reforço)" not in temas

    rlhf = temas[
        "Reinforcement Learning from Human Feedback - RLHF (Aprendizagem por Reforço com Feedback Humano)"
    ]
    assert "Reinforcement Learning from Human Feedback (Aprendizado por Reforço)" in rlhf["aliases"]
    assert rlhf["observacao"] == "Conceito específico RLHF em PT-PT"

    rl = temas["Reinforcement Learning - RL (Aprendizagem por Reforço)"]
    assert "Reinforcement Learning (Aprendizado por Reforço)" in rl["aliases"]
    assert "RL" in rl["aliases"]
    assert rl["observacao"] == "Conceito geral RL em PT-PT"

    # O outro item pendente que apontava para o termo antigo foi atualizado para o novo canónico
    restantes = ler_itens_revisao(revisao_path)
    assert len(restantes) == 1
    assert restantes[0].canonical == "Reinforcement Learning - RL (Aprendizagem por Reforço)"

    # Validação: não permite duas designações equivalentes em separar_e_corrigir
    with pytest.raises(ValueError, match="equivalentes"):
        separar_e_corrigir_item_revisao(
            aliases_path,
            decisoes_path,
            revisao_path,
            restantes[0],
            novo_canonico_raw="RL",
            novo_canonico_existente="rl",
        )


def test_apptest_revisao_separar_e_corrigir(monkeypatch, tmp_path: Path):
    import analyzer as analyzer_mod
    import extrator as extrator_mod
    import servicos as servicos_mod
    import vault_writer as vw_mod

    canon_dir = tmp_path / ".canonicalizacao"
    canon_dir.mkdir(parents=True)
    revisao_path = canon_dir / "revisao.md"
    revisao_path.write_text(
        "# Revisão de canonicalização\n\n"
        "- **tema**: `Fine Tuning (Ajuste fino)` → `Fine-Tuning Supervisionado (Ajuste)` (score 86, método fuzzy)\n",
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
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    assert not at.exception

    at.switch_page("app_pages/manutencao.py")
    at.session_state["manutencao_tarefa_segmented"] = "revisao"
    at.run()
    assert not at.exception

    in_raw = next(t for t in at.text_input if t.key and t.key.startswith("rev_sep_raw_"))
    in_exist = next(t for t in at.text_input if t.key and t.key.startswith("rev_sep_exist_"))
    in_obs_raw = next(t for t in at.text_input if t.key and t.key.startswith("rev_sep_obs_raw_"))
    in_obs_exist = next(t for t in at.text_input if t.key and t.key.startswith("rev_sep_obs_exist_"))

    in_raw.set_value("Fine-Tuning (Ajuste Fino)")
    in_exist.set_value("Supervised Fine-Tuning - SFT (Ajuste Fino Supervisionado)")
    in_obs_raw.set_value("Termo genérico")
    in_obs_exist.set_value("Termo específico com sigla")

    btn_guardar = next(b for b in at.button if b.label == "Guardar separados")
    btn_guardar.click().run()
    assert not at.exception
    assert ler_itens_revisao(revisao_path) == []

    aliases = yaml.safe_load((canon_dir / "aliases.yaml").read_text(encoding="utf-8"))
    assert "Fine-Tuning (Ajuste Fino)" in aliases["tema"]
    assert "Supervised Fine-Tuning - SFT (Ajuste Fino Supervisionado)" in aliases["tema"]
    assert (
        aliases["tema"]["Supervised Fine-Tuning - SFT (Ajuste Fino Supervisionado)"]["observacao"]
        == "Termo específico com sigla"
    )
