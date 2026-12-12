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

            INSERT INTO itemTypes VALUES (1, 'preprint'), (2, 'journalArticle'), (3, 'attachment');
            INSERT INTO fields VALUES (1, 'title'), (2, 'date'), (3, 'DOI');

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