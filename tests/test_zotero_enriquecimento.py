from __future__ import annotations

import sqlite3
from pathlib import Path

from models import AnaliseVideo, ObraCitada
from vault.core import ObsidianVaultWriter
from zotero_catalogo import CatalogoZotero


def _criar_base_zotero_teste(zotero_dir: Path) -> None:
    """Cria uma base SQLite mínima compatível com o Zotero 10 e um PDF em storage/."""
    zotero_dir.mkdir(parents=True, exist_ok=True)
    db_path = zotero_dir / "zotero.sqlite"

    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
            CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
            CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT, valueNormalized TEXT);
            CREATE TABLE items (
                itemID INTEGER PRIMARY KEY,
                itemTypeID INTEGER,
                key TEXT,
                dateAdded TEXT
                
            );
            CREATE TABLE itemData (
                itemID INTEGER,
                fieldID INTEGER,
                valueID INTEGER
            );
            CREATE TABLE creators (
                creatorID INTEGER PRIMARY KEY,
                firstName TEXT,
                lastName TEXT
            );
            CREATE TABLE itemCreators (
                itemID INTEGER,
                creatorID INTEGER,
                orderIndex INTEGER
            );
            CREATE TABLE itemAttachments (
                itemID INTEGER PRIMARY KEY,
                parentItemID INTEGER,
                linkMode INTEGER,
                contentType TEXT,
                path TEXT
            );
            CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY);

            INSERT INTO itemTypes VALUES (1, 'preprint'), (2, 'journalArticle'), (3, 'attachment'), (4, 'webpage'), (5, 'blogPost');
            INSERT INTO fields VALUES (1, 'title'), (2, 'date'), (3, 'DOI'), (4, 'url');

            -- Artigo principal com PDF em storage/
            INSERT INTO items VALUES (10, 1, 'ITEMKEY1', '2024-01-01 00:00:00');
            INSERT INTO items VALUES (20, 3, 'ATTKEY1', '2024-01-01 00:00:00');
            INSERT INTO itemDataValues VALUES
                (1, 'code2vec: Learning Distributed Representations of Code', 'code2vec learning distributed representations of code'),
                (2, '2018-10-30', '2018-10-30'),
                (3, '10.48550/arXiv.1803.09473', '10.48550/arxiv.1803.09473');
            INSERT INTO itemData VALUES (10, 1, 1), (10, 2, 2), (10, 3, 3);

            INSERT INTO creators VALUES (1, 'Uri', 'Alon'), (2, 'Omer', 'Levy');
            INSERT INTO itemCreators VALUES (10, 1, 0), (10, 2, 1);

            -- Anexo PDF em storage/ATTKEY1/
            INSERT INTO itemAttachments VALUES (
                20, 10, 1, 'application/pdf', 'storage:code2vec.pdf'
            );
            """
        )
        conn.commit()
    finally:
        conn.close()

    pasta_pdf = zotero_dir / "storage" / "ATTKEY1"
    pasta_pdf.mkdir(parents=True, exist_ok=True)
    (pasta_pdf / "code2vec.pdf").write_bytes(b"%PDF-1.4 fake pdf para teste")


def _analise_com_obra(titulo_obra: str, criador: str = "Uri Alon") -> AnaliseVideo:
    return AnaliseVideo(
        titulo_sugerido="Representação de Código em Vetores",
        resumo_executivo="Resumo sobre representação distribuída de código.",
        takeaways_principais=["Embeddings de AST permitem comparar funções."],
        pessoas=[],
        obras=[
            ObraCitada(
                titulo=titulo_obra,
                tipo="artigo",
                autor_ou_criador=criador,
                contexto="Referido no vídeo para explicar embeddings de código.",
            )
        ],
        temas=["Aprendizagem Automática", "Engenharia de Software"],
        organizacoes=[],
        artefactos=[],
        recursos_e_links=[],
        capitulos=[],
    )


def test_nota_de_obra_com_match_no_zotero_inclui_uri_pdf(tmp_path: Path):
    zotero_dir = tmp_path / "zotero"
    vault_dir = tmp_path / "vault"
    _criar_base_zotero_teste(zotero_dir)

    catalogo = CatalogoZotero(zotero_dir=zotero_dir)
    catalogo.carregar()

    writer = ObsidianVaultWriter(
        vault_path=str(vault_dir),
        validar_links=False,
        catalogo_zotero=catalogo,
    )
    dados_video = {
        "titulo": "Embeddings de Código",
        "canal": "Canal IA",
        "canal_url": "https://www.youtube.com/@canalia",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=testCode2Vec",
        "descricao": "",
    }

    writer.salvar_video(
        dados_video,
        _analise_com_obra("code2vec: Learning Distributed Representations of Code"),
        data_leitura="2026-12-06",
    )

    notas_obras = list((vault_dir / "Livros").glob("*.md"))
    assert len(notas_obras) == 1
    conteudo = notas_obras[0].read_text(encoding="utf-8")


    assert "zotero://open-pdf/library/items/ATTKEY1" in conteudo
    assert "10.48550/arxiv.1803.09473" in conteudo.lower()


def test_nota_de_obra_sem_match_no_zotero_nao_cria_seccao_zotero(tmp_path: Path):
    zotero_dir = tmp_path / "zotero"
    vault_dir = tmp_path / "vault"
    _criar_base_zotero_teste(zotero_dir)

    catalogo = CatalogoZotero(zotero_dir=zotero_dir)
    catalogo.carregar()

    writer = ObsidianVaultWriter(
        vault_path=str(vault_dir),
        validar_links=False,
        catalogo_zotero=catalogo,
    )
    dados_video = {
        "titulo": "Tema Sem Correspondência",
        "canal": "Canal IA",
        "canal_url": "https://www.youtube.com/@canalia",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=testSemMatch",
        "descricao": "",
    }

    writer.salvar_video(
        dados_video,
        _analise_com_obra("Um Paper Completamente Inexistente Sobre Aquários", criador="Ninguém"),
        data_leitura="2026-12-06",
    )

    notas_obras = list((vault_dir / "Livros").glob("*.md"))
    assert len(notas_obras) == 1
    conteudo = notas_obras[0].read_text(encoding="utf-8")

    assert "zotero://open-pdf/" not in conteudo
    assert "## Zotero" not in conteudo


def test_nota_de_obra_web_no_zotero_inclui_link_externo(tmp_path: Path):
    zotero_dir = tmp_path / "zotero"
    vault_dir = tmp_path / "vault"
    _criar_base_zotero_teste(zotero_dir)

    conn = sqlite3.connect(zotero_dir / "zotero.sqlite")
    try:
        conn.executescript(
            """
            INSERT INTO items VALUES (30, 4, 'WEBKEY1', '2026-12-01 00:00:00');
            INSERT INTO itemDataValues VALUES
                (10, 'The Bitter Lesson', 'the bitter lesson'),
                (11, '2019-03-13', '2019-03-13'),
                (12, 'http://www.incompleteideas.net/IncIdeas/BitterLesson.html', 'http://www.incompleteideas.net/incideas/bitterlesson.html');
            INSERT INTO itemData VALUES (30, 1, 10), (30, 2, 11), (30, 4, 12);
            INSERT INTO creators VALUES (10, 'Rich', 'Sutton');
            INSERT INTO itemCreators VALUES (30, 10, 0);
            """
        )
        conn.commit()
    finally:
        conn.close()

    catalogo = CatalogoZotero(zotero_dir=zotero_dir)
    catalogo.carregar()

    writer = ObsidianVaultWriter(
        vault_path=str(vault_dir),
        validar_links=False,
        catalogo_zotero=catalogo,
    )
    dados_video = {
        "titulo": "Lições de Escala",
        "canal": "Canal IA",
        "canal_url": "https://www.youtube.com/@canalia",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=testBitterLesson",
        "descricao": "",
    }

    writer.salvar_video(
        dados_video,
        _analise_com_obra("The Bitter Lesson", criador="Rich Sutton"),
        data_leitura="2026-12-06",
    )

    notas_obras = list((vault_dir / "Livros").glob("*.md"))
    assert len(notas_obras) == 1
    conteudo = notas_obras[0].read_text(encoding="utf-8")

    assert "- **Tipo:** Página web" in conteudo
    assert "- **Link:** [Abrir na web](http://www.incompleteideas.net/IncIdeas/BitterLesson.html)" in conteudo
    assert "zotero://select/library/items/WEBKEY1" in conteudo


def test_catalogo_zotero_fallback_url_de_anexo_link_web(tmp_path: Path):
    zotero_dir = tmp_path / "zotero"
    _criar_base_zotero_teste(zotero_dir)

    conn = sqlite3.connect(zotero_dir / "zotero.sqlite")
    try:
        conn.executescript(
            """
            INSERT INTO items VALUES (40, 5, 'BLOGKEY1', '2026-12-02 00:00:00');
            INSERT INTO items VALUES (41, 3, 'LINKATT1', '2026-12-02 00:00:00');
            INSERT INTO itemDataValues VALUES
                (20, 'Ensaio Sobre Pensamento Lento', 'ensaio sobre pensamento lento'),
                (21, 'https://exemplo.com/ensaio', 'https://exemplo.com/ensaio');
            INSERT INTO itemData VALUES (40, 1, 20), (41, 4, 21);
            INSERT INTO itemAttachments VALUES (41, 40, 3, 'text/html', NULL);
            """
        )
        conn.commit()
    finally:
        conn.close()

    catalogo = CatalogoZotero(zotero_dir=zotero_dir)
    catalogo.carregar()

    match = catalogo.corresponder("Ensaio Sobre Pensamento Lento")
    assert match is not None
    entrada, _score = match
    assert entrada.item_type == "blogPost"
    assert entrada.url == "https://exemplo.com/ensaio"
    assert entrada.anexos_snapshot == []


def test_nota_de_obra_com_snapshot_html_sem_pdf_mostra_zotero_e_browser(tmp_path: Path):
    zotero_dir = tmp_path / "zotero"
    vault_dir = tmp_path / "vault"
    _criar_base_zotero_teste(zotero_dir)

    conn = sqlite3.connect(zotero_dir / "zotero.sqlite")
    try:
        conn.executescript(
            """
            INSERT INTO items VALUES (50, 4, 'SNAPITEM1', '2026-12-03 00:00:00');
            INSERT INTO items VALUES (51, 3, 'SNAPATT1', '2026-12-03 00:00:00');
            INSERT INTO itemDataValues VALUES
                (30, 'Learn more programming languages', 'learn more programming languages'),
                (31, 'https://registerspill.thorstenball.com/p/learn-more', 'https://registerspill.thorstenball.com/p/learn-more');
            INSERT INTO itemData VALUES (50, 1, 30), (50, 4, 31);
            INSERT INTO itemAttachments VALUES (51, 50, 1, 'text/html', 'storage:learn-more.html');
            """
        )
        conn.commit()
    finally:
        conn.close()

    pasta_snap = zotero_dir / "storage" / "SNAPATT1"
    pasta_snap.mkdir(parents=True, exist_ok=True)
    ficheiro_snap = pasta_snap / "learn-more.html"
    ficheiro_snap.write_text("<html><body>Snapshot teste</body></html>", encoding="utf-8")

    catalogo = CatalogoZotero(zotero_dir=zotero_dir)
    catalogo.carregar()

    writer = ObsidianVaultWriter(
        vault_path=str(vault_dir),
        validar_links=False,
        catalogo_zotero=catalogo,
    )
    dados_video = {
        "titulo": "Linguagens de Programação",
        "canal": "Canal Dev",
        "canal_url": "https://www.youtube.com/@canaldev",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=testSnapWeb1",
        "descricao": "",
    }

    writer.salvar_video(
        dados_video,
        _analise_com_obra("Learn more programming languages", criador="Thorsten Ball"),
        data_leitura="2026-12-06",
    )

    notas_obras = list((vault_dir / "Livros").glob("*.md"))
    assert len(notas_obras) == 1
    conteudo = notas_obras[0].read_text(encoding="utf-8")

    uri_esperado = ficheiro_snap.resolve().as_uri()
    assert (
        f"- **Snapshot:** [Abrir no Zotero](zotero://select/library/items/SNAPATT1) · "
        f"[Abrir no browser]({uri_esperado})"
    ) in conteudo
    assert "**PDF (comentários):**" not in conteudo


def test_nota_de_obra_com_pdf_e_snapshot_prefere_pdf(tmp_path: Path):
    zotero_dir = tmp_path / "zotero"
    vault_dir = tmp_path / "vault"
    _criar_base_zotero_teste(zotero_dir)

    # Adiciona também um snapshot HTML ao item 10 (que já tem o PDF ATTKEY1)
    conn = sqlite3.connect(zotero_dir / "zotero.sqlite")
    try:
        conn.executescript(
            """
            INSERT INTO items VALUES (21, 3, 'SNAPARXIV1', '2024-01-01 00:00:00');
            INSERT INTO itemAttachments VALUES (21, 10, 1, 'text/html', 'storage:1803.html');
            """
        )
        conn.commit()
    finally:
        conn.close()

    pasta_snap = zotero_dir / "storage" / "SNAPARXIV1"
    pasta_snap.mkdir(parents=True, exist_ok=True)
    (pasta_snap / "1803.html").write_text("<html><body>arXiv abstract</body></html>", encoding="utf-8")

    catalogo = CatalogoZotero(zotero_dir=zotero_dir)
    catalogo.carregar()

    writer = ObsidianVaultWriter(
        vault_path=str(vault_dir),
        validar_links=False,
        catalogo_zotero=catalogo,
    )
    dados_video = {
        "titulo": "Embeddings de Código",
        "canal": "Canal IA",
        "canal_url": "https://www.youtube.com/@canalia",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=testPdfSobreSnap",
        "descricao": "",
    }

    writer.salvar_video(
        dados_video,
        _analise_com_obra("code2vec: Learning Distributed Representations of Code"),
        data_leitura="2026-12-06",
    )

    notas_obras = list((vault_dir / "Livros").glob("*.md"))
    assert len(notas_obras) == 1
    conteudo = notas_obras[0].read_text(encoding="utf-8")

    assert "- **PDF (comentários):** [Abrir PDF no Zotero](zotero://open-pdf/library/items/ATTKEY1)" in conteudo
    assert "- **Snapshot:**" not in conteudo


def test_snapshot_sem_ficheiro_local_mostra_apenas_link_zotero(tmp_path: Path):
    from zotero_enriquecimento import formatar_seccao_zotero

    zotero_dir = tmp_path / "zotero"
    _criar_base_zotero_teste(zotero_dir)

    conn = sqlite3.connect(zotero_dir / "zotero.sqlite")
    try:
        conn.executescript(
            """
            INSERT INTO items VALUES (60, 4, 'SNAPMISS1', '2026-12-04 00:00:00');
            INSERT INTO items VALUES (61, 3, 'SNAPATT2', '2026-12-04 00:00:00');
            INSERT INTO itemDataValues VALUES (40, 'Página Sem Ficheiro Local', 'pagina sem ficheiro local');
            INSERT INTO itemData VALUES (60, 1, 40);
            INSERT INTO itemAttachments VALUES (61, 60, 1, 'text/html', 'storage:em_falta.html');
            """
        )
        conn.commit()
    finally:
        conn.close()

    catalogo = CatalogoZotero(zotero_dir=zotero_dir)
    catalogo.carregar()

    match = catalogo.corresponder("Página Sem Ficheiro Local")
    assert match is not None
    entrada, _ = match
    seccao = formatar_seccao_zotero(entrada)

    assert "- **Snapshot:** [Abrir no Zotero](zotero://select/library/items/SNAPATT2)\n" in seccao
    assert "Abrir no browser" not in seccao