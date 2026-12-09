import json
import time
from pathlib import Path

import config
from models import AnaliseVideo, ObraCitada, PessoaMencionada
from vault_writer import ObsidianVaultWriter


def _escrever_snapshot(snapshot: Path, livros: list[dict]) -> None:
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_text(
        json.dumps({"gerado_em": time.time(), "livros": livros}),
        encoding="utf-8",
    )


def test_resolver_enriquecimentos_usa_config_e_pessoas_mencionadas(tmp_path, monkeypatch):
    bib_dir = tmp_path / "MinhaBiblioteca"
    bib_dir.mkdir()
    cache_dir = tmp_path / "cache_calibre"

    monkeypatch.setattr(
        config,
        "BIBLIOTECA_CALIBRE_PADRAO",
        config.BibliotecaCalibreConfig(
            nome="MinhaBib",
            caminho=bib_dir,
            url_nome="MinhaBib",
        ),
    )
    monkeypatch.setattr(config, "PASTA_CACHE_CALIBRE_PADRAO", cache_dir)

    from calibre_catalogo import resolver_caminho_catalogo_cache

    snapshot = resolver_caminho_catalogo_cache(
        biblioteca_path=bib_dir,
        nome_biblioteca="MinhaBib",
        cache_dir=cache_dir,
    )
    epub_path = bib_dir / "Paul Halpern" / "Synchronicity (2).epub"
    epub_path.parent.mkdir(parents=True, exist_ok=True)
    epub_path.write_text("dummy", encoding="utf-8")
    _escrever_snapshot(
        snapshot,
        [
            {
                "book_id": 2,
                "titulo": "Synchronicity",
                "autores": ["Paul Halpern"],
                "ficheiros": [str(epub_path)],
                "formatos": ["EPUB"],
            }
        ],
    )

    writer = ObsidianVaultWriter(str(tmp_path / "vault"), validar_links=False)
    obras = [ObraCitada(titulo="Obra Desconhecida", tipo="livro", autores=[])]
    pessoas = [PessoaMencionada(nome="Paul Halpern", papel_ou_bio="Físico.")]

    mapa = writer._resolver_enriquecimentos_obras(obras, pessoas=pessoas)

    assert mapa is not None
    enr = mapa["obra desconhecida"]
    assert enr.estado == "nao_encontrado"
    assert [lv.book_id for lv in enr.outros_livros_autor] == [2]
    assert enr.outros_livros_autor[0].biblioteca_url_nome == "MinhaBib"


def test_bloco_calibre_inclui_link_calibre_e_fallback_file(tmp_path, monkeypatch):
    bib_dir = tmp_path / "Lib"
    bib_dir.mkdir()
    cache_dir = tmp_path / "cache"

    monkeypatch.setattr(
        config,
        "BIBLIOTECA_CALIBRE_PADRAO",
        config.BibliotecaCalibreConfig(nome="Principal", caminho=bib_dir, url_nome="Principal"),
    )
    monkeypatch.setattr(config, "PASTA_CACHE_CALIBRE_PADRAO", cache_dir)

    from calibre_catalogo import resolver_caminho_catalogo_cache

    snapshot = resolver_caminho_catalogo_cache(
        biblioteca_path=bib_dir,
        nome_biblioteca="Principal",
        cache_dir=cache_dir,
    )
    epub_path = bib_dir / "Autor" / "Thinking, Fast and Slow (10).epub"
    epub_path.parent.mkdir(parents=True, exist_ok=True)
    epub_path.write_text("dummy", encoding="utf-8")
    _escrever_snapshot(
        snapshot,
        [
            {
                "book_id": 10,
                "titulo": "Thinking, Fast and Slow",
                "autores": ["Daniel Kahneman"],
                "ficheiros": [str(epub_path)],
                "formatos": ["EPUB"],
            }
        ],
    )

    writer = ObsidianVaultWriter(str(tmp_path / "vault"), validar_links=False)
    analise = AnaliseVideo(
        titulo_sugerido="Vídeo Teste",
        resumo_executivo="Resumo.",
        takeaways_principais=["Ponto 1"],
        temas=["Psicologia"],
        pessoas=[PessoaMencionada(nome="Daniel Kahneman", papel_ou_bio="Psicólogo.")],
        obras=[
            ObraCitada(
                titulo="Thinking, Fast and Slow",
                tipo="livro",
                autores=["Daniel Kahneman"],
            )
        ],
    )
    writer.salvar_video(
        {
            "id": "vid123",
            "titulo": "Vídeo Teste",
            "canal": "Canal Teste",
            "url": "https://youtu.be/vid123",
            "data": "2026-01-01",
        },
        analise,
        data_leitura="2026-12-04",
    )

    nota_livro = (Path(tmp_path) / "vault" / config.PASTA_LIVROS / "Thinking, Fast and Slow.md").read_text(
        encoding="utf-8"
    )
    assert "### 📚 Calibre" in nota_livro
    assert "[Abrir no Calibre](<calibre://show-book/Principal/10>)" in nota_livro
    assert "[Abrir ficheiro](<file:///" in nota_livro
    assert "`[EPUB]`" in nota_livro


def test_main_resolver_biblioteca_calibre_por_nome_e_caminho(tmp_path, monkeypatch):
    import main

    bib_sec = config.BibliotecaCalibreConfig(
        nome="Tecnica",
        caminho=tmp_path / "BibTecnica",
        url_nome="Tecnica",
    )
    monkeypatch.setattr(
        config,
        "BIBLIOTECAS_CALIBRE_CONHECIDAS",
        [config.BIBLIOTECA_CALIBRE_PADRAO, bib_sec],
    )

    assert main._resolver_biblioteca_calibre(None) == config.BIBLIOTECA_CALIBRE_PADRAO
    assert main._resolver_biblioteca_calibre("tecnica") == bib_sec

    outra_pasta = tmp_path / "OutraBib"
    outra_pasta.mkdir()
    resolvida = main._resolver_biblioteca_calibre(str(outra_pasta))
    assert resolvida.caminho == outra_pasta
    assert resolvida.nome == "OutraBib"
    assert resolvida.url_nome == "OutraBib"


def test_menu_interativo_opcao8_muda_biblioteca_calibre(tmp_path, monkeypatch):
    import main
    
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir(parents=True, exist_ok=True)

    bib_sec = config.BibliotecaCalibreConfig(
        nome="Tecnica",
        caminho=tmp_path / "BibTecnica",
        url_nome="Tecnica",
    )
    monkeypatch.setattr(
        config,
        "BIBLIOTECAS_CALIBRE_CONHECIDAS",
        [config.BIBLIOTECA_CALIBRE_PADRAO, bib_sec],
    )

    writers_criados = []
    monkeypatch.setattr(main, "YouTubeExtractor", lambda *a, **kw: object())
    monkeypatch.setattr(main, "VideoAnalyzer", lambda *a, **kw: object())
    monkeypatch.setattr(
        main,
        "ObsidianVaultWriter",
        lambda vault, **kw: writers_criados.append(kw.get("biblioteca_calibre")) or object(),
    )

    entradas = iter(["8", "2", "0"])
    monkeypatch.setattr("builtins.input", lambda _="": next(entradas))

    main.menu_interativo(vault_path=str(vault_dir))   # ← era str(tmp_path / "vault")

    assert len(writers_criados) == 2
    assert writers_criados[0] == config.BIBLIOTECA_CALIBRE_PADRAO
    assert writers_criados[1] == bib_sec


def test_pessoa_mencionada_recebe_bloco_calibre_e_backfill_atualiza_existentes(tmp_path, monkeypatch):
    bib_dir = tmp_path / "LibPessoas"
    bib_dir.mkdir()
    cache_dir = tmp_path / "cache"

    monkeypatch.setattr(
        config,
        "BIBLIOTECA_CALIBRE_PADRAO",
        config.BibliotecaCalibreConfig(nome="Principal", caminho=bib_dir, url_nome="Principal"),
    )
    monkeypatch.setattr(config, "PASTA_CACHE_CALIBRE_PADRAO", cache_dir)

    from calibre_catalogo import resolver_caminho_catalogo_cache

    snapshot = resolver_caminho_catalogo_cache(
        biblioteca_path=bib_dir,
        nome_biblioteca="Principal",
        cache_dir=cache_dir,
    )
    epub_path = bib_dir / "Daron Acemoglu" / "Power and Progress (42).epub"
    epub_path.parent.mkdir(parents=True, exist_ok=True)
    epub_path.write_text("dummy", encoding="utf-8")
    _escrever_snapshot(
        snapshot,
        [
            {
                "book_id": 42,
                "titulo": "Power and Progress",
                "autores": ["Daron Acemoglu", "Simon Johnson"],
                "ficheiros": [str(epub_path)],
                "formatos": ["EPUB"],
            }
        ],
    )

    vault_dir = tmp_path / "vault"
    writer = ObsidianVaultWriter(str(vault_dir), validar_links=False)

    # 1) Nota existente criada antes da integração Calibre
    nota_existente = vault_dir / config.PASTA_PESSOAS / "Daron Acemoglu.md"
    nota_existente.write_text(
        "---\ntipo: pessoa\ntags:\n  - pessoa\naliases: []\nobras: []\n---\n"
        "# Daron Acemoglu\n\n"
        "> Economista no MIT.\n\n"
        "### 📚 Obras Relacionadas:\n\n"
        "### 📹 Mencionada nos Vídeos:\n"
        "- [[Video Anterior]]\n",
        encoding="utf-8",
    )

    stats1 = writer.enriquecer_pessoas_existentes_calibre()
    assert stats1 == {"verificadas": 1, "com_correspondencia": 1, "atualizadas": 1}

    conteudo_apos = nota_existente.read_text(encoding="utf-8")
    assert "### 📚 No Calibre" in conteudo_apos
    assert "Power and Progress" in conteudo_apos
    assert "[Abrir no Calibre](<calibre://show-book/Principal/42>)" in conteudo_apos
    assert "[[Video Anterior]]" in conteudo_apos

    # Idempotente na segunda execução
    stats2 = writer.enriquecer_pessoas_existentes_calibre()
    assert stats2 == {"verificadas": 1, "com_correspondencia": 1, "atualizadas": 0}

    # 2) Novo vídeo que apenas menciona a pessoa (sem obras citadas)
    analise = AnaliseVideo(
        titulo_sugerido="Novo Video",
        resumo_executivo="Resumo.",
        takeaways_principais=["Ponto 1"],
        temas=["Economia"],
        pessoas=[PessoaMencionada(nome="Daron Acemoglu", papel_ou_bio="Economista no MIT.")],
        obras=[],
    )
    writer.salvar_video(
        {
            "id": "vid999",
            "titulo": "Novo Video",
            "canal": "Canal",
            "url": "https://youtu.be/vid999",
            "data": "2026-01-02",
        },
        analise,
        data_leitura="2026-12-04",
    )

    conteudo_final = nota_existente.read_text(encoding="utf-8")
    assert conteudo_final.count("### 📚 No Calibre") == 1
    assert "[[Novo Video]]" in conteudo_final
