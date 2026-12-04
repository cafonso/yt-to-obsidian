from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import List

from models import ObraCitada
from vault.entidades import (
    EntidadesWriter,
    _chave_dedup,
    _gerar_link_obsidian,
    _rotulo_formato,
)


@dataclass
class _LivroFake:
    titulo: str
    autores: List[str] = field(default_factory=list)
    _caminho: Path | None = None

    def caminho_ficheiro(self) -> str | None:
        return str(self._caminho) if self._caminho is not None else None


def _criar_writer(tmp_path: Path) -> EntidadesWriter:
    core_fake = SimpleNamespace(
        vault_path=tmp_path,
        pasta_livros=tmp_path / "Livros",
        pasta_pessoas=tmp_path / "Pessoas",
        pasta_organizacoes=tmp_path / "Organizações",
        pasta_temas=tmp_path / "Temas",
        pasta_artefactos=tmp_path / "Artefactos",
    )
    core_fake.pasta_livros.mkdir(parents=True, exist_ok=True)
    return EntidadesWriter(core_fake)  # type: ignore[arg-type]


def test_gerar_link_obsidian_e_rotulo_formato(tmp_path: Path):
    ficheiro_epub = tmp_path / "The Rational Optimist.epub"
    ficheiro_epub.write_text("dummy", encoding="utf-8")

    link = _gerar_link_obsidian(ficheiro_epub, "Abrir ficheiro")
    rotulo = _rotulo_formato(ficheiro_epub)

    assert link.startswith("[Abrir ficheiro](<file:///")
    assert link.endswith(">)")
    assert "The%20Rational%20Optimist.epub" in link
    assert rotulo == " `[EPUB]`"


def test_chave_dedup_ignora_parenteses_e_tracos():
    assert _chave_dedup("Superintelligence (2014)") == _chave_dedup("superintelligence")
    assert _chave_dedup("[[Sistemas — Multi-Agente]]") == _chave_dedup("Sistemas Multi-Agente")


def test_formatar_bloco_calibre_com_livro_e_outros_formatos(tmp_path: Path):
    writer = _criar_writer(tmp_path)

    epub_path = tmp_path / "Rational Optimist.epub"
    pdf_path = tmp_path / "Genome.pdf"
    djvu_path = tmp_path / "Origins of Virtue.djvu"
    for p in (epub_path, pdf_path, djvu_path):
        p.write_text("x", encoding="utf-8")

    livro_principal = _LivroFake(
        titulo="The Rational Optimist: How Prosperity Evolves",
        autores=["Matt Ridley"],
        _caminho=epub_path,
    )
    outros_livros = [
        _LivroFake(
            titulo="Genome: The Autobiography of a Species in 23 Chapters",
            autores=["Matt Ridley"],
            _caminho=pdf_path,
        ),
        _LivroFake(
            titulo="The Origins of Virtue",
            autores=["Matt Ridley"],
            _caminho=djvu_path,
        ),
        _LivroFake(
            titulo="Livro Sem Ficheiro",
            autores=["Matt Ridley"],
            _caminho=None,
        ),
    ]

    enriquecimento = SimpleNamespace(
        estado="encontrado",
        livro=livro_principal,
        candidatos=[],
        outros_livros_autor=outros_livros,
    )

    bloco = writer._formatar_bloco_calibre(enriquecimento)  # type: ignore[arg-type]

    assert "### 📚 Calibre" in bloco
    assert "[Abrir ficheiro](<file:///" in bloco
    assert "`[EPUB]`" in bloco
    assert "[Abrir](<file:///" in bloco
    assert "`[PDF]`" in bloco
    assert "`[DJVU]`" in bloco
    assert "Livro Sem Ficheiro" in bloco
    # Garante que o caminho literal longo em texto simples não é despejado na linha
    assert str(epub_path) not in bloco
    assert str(pdf_path) not in bloco


def test_formatar_bloco_calibre_nao_encontrado_sem_outros_devolve_vazio(tmp_path: Path):
    writer = _criar_writer(tmp_path)
    enriquecimento = SimpleNamespace(
        estado="nao_encontrado",
        livro=None,
        candidatos=[],
        outros_livros_autor=[],
    )

    assert writer._formatar_bloco_calibre(enriquecimento) == ""  # type: ignore[arg-type]


def test_formatar_bloco_calibre_ambiguo_lista_candidatos(tmp_path: Path):
    writer = _criar_writer(tmp_path)
    enriquecimento = SimpleNamespace(
        estado="ambiguo",
        livro=None,
        candidatos=[
            SimpleNamespace(titulo="Candidato A"),
            SimpleNamespace(titulo="Candidato B"),
        ],
        outros_livros_autor=[],
    )

    bloco = writer._formatar_bloco_calibre(enriquecimento)  # type: ignore[arg-type]
    assert "Correspondência ambígua no catálogo:" in bloco
    assert "Candidato A, Candidato B" in bloco