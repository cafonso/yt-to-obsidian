"""Testes para troca de base de dados Zotero na CLI, menu interativo e Streamlit."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
import main
import servicos


def _criar_zotero_sqlite_minimo(pasta: Path, titulo: str = "Paper Teste") -> Path:
    """Cria uma base de dados zotero.sqlite mínima válida numa pasta."""
    pasta.mkdir(parents=True, exist_ok=True)
    db_path = pasta / "zotero.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
            CREATE TABLE items (itemID INTEGER PRIMARY KEY, itemTypeID INTEGER, key TEXT, dateAdded TEXT);
            CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY);
            CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
            CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT);
            CREATE TABLE itemData (itemID INTEGER, fieldID INTEGER, valueID INTEGER);
            CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT, lastName TEXT);
            CREATE TABLE itemCreators (itemID INTEGER, creatorID INTEGER, orderIndex INTEGER);
            CREATE TABLE itemAttachments (itemID INTEGER PRIMARY KEY, parentItemID INTEGER, linkMode INTEGER, contentType TEXT, path TEXT);
            """
        )
        conn.execute("INSERT INTO itemTypes VALUES (1, 'journalArticle')")
        conn.execute("INSERT INTO items VALUES (10, 1, 'ABC12345', '2026-01-01 10:00:00')")
        conn.execute("INSERT INTO fields VALUES (1, 'title')")
        conn.execute("INSERT INTO itemDataValues VALUES (1, ?)", (titulo,))
        conn.execute("INSERT INTO itemData VALUES (10, 1, 1)")
        conn.commit()
    finally:
        conn.close()
    return db_path


def test_carregar_config_preenche_biblioteca_zotero_padrao(tmp_path: Path):
    zot_dir = tmp_path / "ZoteroPrincipal"
    cfg = config.carregar_config(
        env={
            "OBSIDIAN_VAULT_PATH": str(tmp_path / "Vault"),
            "ZOTERO_DATA_DIR": str(zot_dir),
            "ZOTERO_ATIVADO": "1",
        }
    )
    assert cfg.zotero_ativado is True
    assert cfg.biblioteca_zotero_padrao == config.BibliotecaZoteroConfig(
        nome="Principal", caminho=zot_dir
    )
    assert cfg.bibliotecas_zotero_conhecidas == (cfg.biblioteca_zotero_padrao,)


def test_resolver_biblioteca_e_catalogo_zotero_por_nome_pasta_sqlite_e_desativado(
    monkeypatch, tmp_path: Path
):
    pasta_a = tmp_path / "ZoteroA"
    pasta_b = tmp_path / "ZoteroB"
    _criar_zotero_sqlite_minimo(pasta_a, titulo="Artigo A")
    db_b = _criar_zotero_sqlite_minimo(pasta_b, titulo="Artigo B")

    bib_a = config.BibliotecaZoteroConfig(nome="Investigacao", caminho=pasta_a)
    monkeypatch.setattr(config, "ZOTERO_ATIVADO", False)
    monkeypatch.setattr(config, "ZOTERO_DATA_DIR", None)
    monkeypatch.setattr(config, "BIBLIOTECA_ZOTERO_PADRAO", None)
    monkeypatch.setattr(config, "BIBLIOTECAS_ZOTERO_CONHECIDAS", [bib_a])

    # Por nome conhecido (case-insensitive)
    assert servicos.resolver_biblioteca_zotero("investigacao") == bib_a

    # Por caminho direto ao ficheiro zotero.sqlite -> normaliza para a pasta pai
    bib_b = servicos.resolver_biblioteca_zotero(str(db_b))
    assert bib_b is not None
    assert bib_b.caminho == pasta_b

    # Carregamento explícito funciona mesmo quando ZOTERO_ATIVADO=False por omissão
    cat_b = servicos.resolver_catalogo_zotero(db_b)
    assert cat_b is not None
    assert len(cat_b.entradas) == 1
    assert cat_b.entradas[0].titulo == "Artigo B"

    # Desativar explicitamente
    assert servicos.resolver_biblioteca_zotero("desativado") is None
    assert servicos.resolver_biblioteca_zotero("off") is None
    assert servicos.resolver_biblioteca_zotero(str(tmp_path / "inexistente")) is None


def test_menu_interativo_opcao14_muda_e_desativa_base_dados_zotero(
    monkeypatch, tmp_path: Path
):
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    pasta_a = tmp_path / "ZoteroA"
    pasta_b = tmp_path / "ZoteroB"
    _criar_zotero_sqlite_minimo(pasta_a, titulo="Artigo A")
    db_b = _criar_zotero_sqlite_minimo(pasta_b, titulo="Artigo B")

    bib_a = config.BibliotecaZoteroConfig(nome="Principal", caminho=pasta_a)
    monkeypatch.setattr(config, "ZOTERO_ATIVADO", True)
    monkeypatch.setattr(config, "ZOTERO_DATA_DIR", pasta_a)
    monkeypatch.setattr(config, "BIBLIOTECA_ZOTERO_PADRAO", bib_a)
    monkeypatch.setattr(config, "BIBLIOTECAS_ZOTERO_CONHECIDAS", [bib_a])

    writers_criados: list[object] = []

    def _fake_writer(*args, **kwargs):
        writers_criados.append(kwargs.get("catalogo_zotero"))
        return SimpleNamespace()

    entradas = iter(["14", str(db_b), "14", "desativado", "0"])
    monkeypatch.setattr("builtins.input", lambda _="": next(entradas))
    monkeypatch.setattr(main, "YouTubeExtractor", lambda: SimpleNamespace())
    monkeypatch.setattr(main, "VideoAnalyzer", lambda *a, **kw: SimpleNamespace())
    monkeypatch.setattr(main, "ObsidianVaultWriter", _fake_writer)

    main.menu_interativo(vault_path=str(vault_dir))

    # 1º writer: inicial (Artigo A); 2º writer: trocado para ZoteroB (Artigo B); 3º writer: desativado (None)
    assert len(writers_criados) == 3
    assert writers_criados[0].entradas[0].titulo == "Artigo A"
    assert writers_criados[1].entradas[0].titulo == "Artigo B"
    assert writers_criados[2] is None


def test_cli_flag_zotero_passa_catalogo_selecionado(monkeypatch, tmp_path: Path):
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    pasta_b = tmp_path / "ZoteroCLI"
    db_b = _criar_zotero_sqlite_minimo(pasta_b, titulo="Artigo CLI")

    catalogos_recebidos: list[object] = []

    def _fake_writer(*args, **kwargs):
        catalogos_recebidos.append(kwargs.get("catalogo_zotero"))
        return SimpleNamespace()

    monkeypatch.setattr(main, "YouTubeExtractor", lambda: SimpleNamespace())
    monkeypatch.setattr(main, "VideoAnalyzer", lambda *a, **kw: SimpleNamespace())
    monkeypatch.setattr(main, "ObsidianVaultWriter", _fake_writer)
    monkeypatch.setattr(main, "processar_um_video", lambda *a, **kw: True)
    monkeypatch.setattr(
        "sys.argv",
        [
            "main.py",
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "--vault",
            str(vault_dir),
            "--zotero",
            str(db_b),
        ],
    )

    main.main()

    assert len(catalogos_recebidos) == 1
    assert catalogos_recebidos[0] is not None
    assert catalogos_recebidos[0].entradas[0].titulo == "Artigo CLI"


def test_apptest_configuracao_permite_mudar_e_desativar_zotero(monkeypatch, tmp_path: Path):
    AppTest = pytest.importorskip("streamlit.testing.v1").AppTest
    import ui_shared

    pasta_a = tmp_path / "ZoteroA"
    pasta_b = tmp_path / "ZoteroB"
    _criar_zotero_sqlite_minimo(pasta_a, titulo="Artigo A")
    db_b = _criar_zotero_sqlite_minimo(pasta_b, titulo="Artigo B")

    bib_a = config.BibliotecaZoteroConfig(nome="Principal", caminho=pasta_a)
    monkeypatch.setattr(config, "ZOTERO_ATIVADO", True)
    monkeypatch.setattr(config, "ZOTERO_DATA_DIR", pasta_a)
    monkeypatch.setattr(config, "BIBLIOTECA_ZOTERO_PADRAO", bib_a)
    monkeypatch.setattr(config, "BIBLIOTECAS_ZOTERO_CONHECIDAS", [bib_a])
    ui_shared.limpar_cache_zotero_app()

    app_path = str(Path(__file__).resolve().parent.parent / "app.py")
    at = AppTest.from_file(app_path, default_timeout=15)
    at.session_state["cfg_vault_path"] = str(tmp_path)
    at.run()
    at.switch_page("app_pages/configuracao.py").run()
    assert not at.exception

    # Muda para "Outro caminho..." apontando para ZoteroB/zotero.sqlite
    at.selectbox(key="cfg_zotero_select").set_value(ui_shared.OPCAO_ZOTERO_OUTRO).run()
    assert not at.exception
    at.text_input(key="cfg_zotero_custom_input").set_value(str(db_b)).run()
    assert not at.exception
    assert at.session_state["cfg_zotero_escolha"] == ui_shared.OPCAO_ZOTERO_OUTRO
    assert at.session_state["cfg_zotero_custom_path"] == str(db_b)
    assert any("ZoteroB" in m.value and "1 itens" in m.value for m in at.markdown)

    # Verifica também que a mudança se propaga ao resumo na página Vídeos
    at.switch_page("app_pages/videos.py").run()
    assert not at.exception
    assert any("Zotero: `ZoteroB`" in c.value for c in at.caption)

    # Volta a Configuração e muda para "Desativado"
    at.switch_page("app_pages/configuracao.py").run()
    assert not at.exception
    at.selectbox(key="cfg_zotero_select").set_value(ui_shared.OPCAO_ZOTERO_DESATIVADO).run()
    assert not at.exception
    assert at.session_state["cfg_zotero_escolha"] == ui_shared.OPCAO_ZOTERO_DESATIVADO
    assert any("Desativado" in m.value for m in at.markdown)
    ui_shared.limpar_cache_zotero_app()
