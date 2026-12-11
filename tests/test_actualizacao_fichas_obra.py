from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from calibre_catalogo import CatalogoCalibre, LivroCalibre
from vault.actualizar_fichas_obras import reconciliar_obras_existentes
from vault.core import ObsidianVaultWriter
from zotero_catalogo import AnexoPdfZotero, CatalogoZotero, EntradaZotero

def _criar_writer_teste(tmp_path: Path) -> ObsidianVaultWriter:
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir(parents=True, exist_ok=True)
    return ObsidianVaultWriter(vault_path=vault_dir)

def test_reconciliar_zotero_preserva_nota_manual_e_e_idempotente(tmp_path: Path):
    writer = _criar_writer_teste(tmp_path)
    ficha = writer.pasta_livros / "Godel Machines.md"
    conteudo_inicial = (
        "---\n"
        "tipo: paper\n"
        "autores:\n"
        '  - "[[Jürgen Schmidhuber]]"\n'
        "tags:\n"
        "  - paper\n"
        "---\n"
        "# Gödel Machines: Self-Referential Universal Problem Solvers\n\n"
        "**Tipo:** Paper  \n"
        "**Autor(es):** [[Jürgen Schmidhuber]]\n\n"
        "> Resumo inicial da obra.\n\n"
        "Nota manual do utilizador antes da secção de vídeos.\n"
        "### 📹 Mencionado nos Vídeos:\n"
        "- [[Video Exemplo]]\n"
    )
    ficha.write_text(conteudo_inicial, encoding="utf-8")

    cat_zotero = CatalogoZotero(zotero_dir=tmp_path / "zotero", carregar_ao_iniciar=False)
    cat_zotero._carregado = True
    cat_zotero.entradas = [
        EntradaZotero(
            item_id=1,
            key="ABCD1234",
            item_type="preprint",
            titulo="Gödel Machines: Self-Referential Universal Problem Solvers",
            autores=["Jürgen Schmidhuber"],
            data="2003",
            doi="10.48550/arXiv.cs/0309048",
            anexos_pdf=[
                AnexoPdfZotero(
                    att_key="PDF9876",
                    titulo_ficheiro="godel.pdf",
                    uri_pdf="zotero://open-pdf/library/items/PDF9876",
                    caminho_local=None,
                    existe_localmente=False,
                    link_mode=1,
                )
            ],
        )
    ]
    cat_zotero._por_doi["10.48550/arXiv.cs/0309048"] = cat_zotero.entradas[0]
    cat_zotero._por_titulo_norm["godel machines self referential universal problem solvers"] = (
        cat_zotero.entradas[0]
    )

    res1 = reconciliar_obras_existentes(
        core=writer,
        catalogo_zotero=cat_zotero,
        dry_run=False,
    )
    assert res1.atualizadas == 1
    assert res1.matches_zotero == 1

    texto_pos = ficha.read_text(encoding="utf-8")
    assert "Nota manual do utilizador antes da secção de vídeos." in texto_pos
    assert "### 📹 Mencionado nos Vídeos:\n- [[Video Exemplo]]" in texto_pos
    assert "## Zotero" in texto_pos
    assert "zotero://select/library/items/ABCD1234" in texto_pos
    assert "zotero://open-pdf/library/items/PDF9876" in texto_pos

    # Segunda execução: deve ser totalmente idempotente
    res2 = reconciliar_obras_existentes(
        core=writer,
        catalogo_zotero=cat_zotero,
        dry_run=False,
    )
    assert res2.atualizadas == 0
    assert res2.sem_alteracoes == 1
    assert ficha.read_text(encoding="utf-8") == texto_pos


def test_reconciliar_calibre_e_dry_run_nao_escreve(tmp_path: Path):
    writer = _criar_writer_teste(tmp_path)
    ficha = writer.pasta_livros / "Flashes of Creation.md"
    original = (
        "---\n"
        "tipo: livro\n"
        "autores:\n"
        '  - "[[Paul Halpern]]"\n'
        "tags:\n"
        "  - livro\n"
        "---\n"
        "# Flashes of Creation\n\n"
        "**Tipo:** Livro  \n"
        "**Autor(es):** [[Paul Halpern]]\n"
    )
    ficha.write_text(original, encoding="utf-8")

    livro = LivroCalibre(
        book_id=42,
        titulo="Flashes of Creation",
        autores=["Paul Halpern"],
        ficheiros=[
            str(
                tmp_path
                / "calibre"
                / "Paul Halpern"
                / "Flashes of Creation (42)"
                / "Flashes of Creation - Paul Halpern.epub"
            )
        ],
        formatos=["EPUB"],
        biblioteca_url_nome="Calibre",
    )
    cat_calibre = CatalogoCalibre([livro])

    res_dry = reconciliar_obras_existentes(
        core=writer,
        catalogo_calibre=cat_calibre,
        dry_run=True,
    )
    assert res_dry.atualizadas == 1
    assert res_dry.matches_calibre == 1
    assert ficha.read_text(encoding="utf-8") == original

    res_real = reconciliar_obras_existentes(
        core=writer,
        catalogo_calibre=cat_calibre,
        dry_run=False,
    )
    assert res_real.atualizadas == 1
    assert "### 📚 Calibre" in ficha.read_text(encoding="utf-8")