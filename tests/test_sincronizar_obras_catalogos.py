# tests/test_sincronizar_obras_catalogos.py
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from vault.actualizar_fichas_obras import (
    _ja_existe_ficha_para_obra,
    sincronizar_obras_catalogos,
)


def _criar_core_fake(pasta_livros: Path | None) -> SimpleNamespace:
    def _escrever_atomico(caminho: Path, conteudo: str) -> None:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(conteudo, encoding="utf-8")

    def _adicionar_link_se_nao_existir(
        conteudo: str, cabecalho: str, link: str
    ) -> str:
        if not link or link in conteudo:
            return conteudo
        if cabecalho in conteudo:
            return conteudo.rstrip() + f"\n- {link}\n"
        return conteudo.rstrip() + f"\n\n{cabecalho}\n- {link}\n"

    return SimpleNamespace(
        pasta_livros=pasta_livros,
        pasta_pessoas=pasta_livros.parent / "Pessoas" if pasta_livros else None,
        _escrever_atomico=_escrever_atomico,
        _adicionar_link_se_nao_existir=_adicionar_link_se_nao_existir,
    )


def test_ja_existe_ficha_para_obra_variantes():
    chaves = {
        "o problema dos tres corpos",
        "designing data intensive applications",
    }
    assert _ja_existe_ficha_para_obra("O Problema dos Três Corpos", chaves) is True
    assert (
        _ja_existe_ficha_para_obra(
            "Designing Data-Intensive Applications: The Big Ideas", chaves
        )
        is True
    )
    assert _ja_existe_ficha_para_obra("Livro Completamente Novo", chaves) is False


def test_dry_run_nao_escreve_fichas_nem_estado(tmp_path: Path):
    pasta_livros = tmp_path / "Livros"
    pasta_livros.mkdir()
    estado = tmp_path / ".cache" / "ultima_sincronizacao_obras.json"

    agora = datetime(2026, 12, 11, 18, 0, tzinfo=timezone.utc)
    recente = (agora - timedelta(hours=2)).isoformat()
    antigo = (agora - timedelta(days=30)).isoformat()

    calibre = SimpleNamespace(
        livros=[
            SimpleNamespace(
                titulo="Já Existe",
                autores=["Autor X"],
                adicionado_em=recente,
            ),
            SimpleNamespace(
                titulo="Obra Nova Calibre",
                autores=[],
                adicionado_em=recente,
            ),
            SimpleNamespace(
                titulo="Obra Antiga Calibre",
                autores=[],
                adicionado_em=antigo,
            ),
        ],
        consultar_autor=lambda _nome: SimpleNamespace(encontrado=False),
        consultar_obra=lambda **_kwargs: SimpleNamespace(
            estado="nao_encontrado",
            livro=None,
            candidatos=[],
        ),
    )
    zotero = SimpleNamespace(
        corresponder=lambda **_kwargs: None,
        entradas=[
            SimpleNamespace(
                titulo="Artigo Recente",
                autores=["Investigador C"],
                item_type="journalArticle",
                data_adicao=recente,
                doi="10.1000/artigo-recente",
            )
        ]
    )

    core = _criar_core_fake(pasta_livros)
    res = sincronizar_obras_catalogos(
        core=core,
        catalogo_calibre=calibre,
        catalogo_zotero=zotero,
        criar_novas_recentes=True,
        fallback_dias=7,
        dry_run=True,
        caminho_estado=estado,
        agora=agora,
    )

    assert res.dry_run is True
    assert res.novas_criadas == 3
    assert res.novas_calibre == 2
    assert res.novas_zotero == 1
    assert res.ignoradas_sem_data_ou_antigas == 1
    assert list(pasta_livros.glob("*.md")) == []
    assert not estado.exists()


def test_execucao_real_cria_novidades_ignora_existentes_e_grava_estado(
    tmp_path: Path,
):
    pasta_livros = tmp_path / "Livros"
    pasta_livros.mkdir()
    (pasta_livros / "Ja Existe.md").write_text("# Já Existe\n", encoding="utf-8")

    estado = tmp_path / ".cache" / "ultima_sincronizacao_obras.json"
    agora = datetime(2026, 12, 11, 18, 0, tzinfo=timezone.utc)
    recente = (agora - timedelta(hours=1)).isoformat()

    #
    calibre = SimpleNamespace(
        livros=[
            SimpleNamespace(
                titulo="Já Existe",
                autores=["Autor X"],
                adicionado_em=recente,
            ),
            SimpleNamespace(
                titulo="Obra Nova Calibre",
                autores=[],
                adicionado_em=recente,
            ),
        ],
        consultar_autor=lambda _nome: SimpleNamespace(encontrado=False),
        consultar_obra=lambda **_kwargs: SimpleNamespace(
            estado="nao_encontrado",
            livro=None,
            candidatos=[],
            outros_livros_autor=[],
        ),
    )
    zotero = SimpleNamespace(
        entradas=[],
        corresponder=lambda **_kwargs: None,
    )

    core = _criar_core_fake(pasta_livros)
    res = sincronizar_obras_catalogos(
        core=core,
        catalogo_calibre=calibre,
        catalogo_zotero=zotero,
        criar_novas_recentes=True,
        fallback_dias=7,
        dry_run=False,
        caminho_estado=estado,
        agora=agora,
    )

    assert res.dry_run is False
    assert res.novas_criadas == 1
    assert res.novas_calibre == 1
    assert res.ignoradas_existentes == 1
    assert (pasta_livros / "Obra Nova Calibre.md").exists()
    assert estado.exists()
    payload_estado = json.loads(estado.read_text(encoding="utf-8"))
    assert payload_estado["ultima_sincronizacao_utc"].startswith("2026-12-11T18:00:00")


def test_pasta_livros_inexistente_nao_rebenta(tmp_path: Path):
    core = _criar_core_fake(None)
    res = sincronizar_obras_catalogos(
        core=core,
        catalogo_calibre=SimpleNamespace(livros=[]),
        catalogo_zotero=SimpleNamespace(entradas=[]),
        dry_run=False,
        caminho_estado=tmp_path / "estado.json",
    )
    assert res.novas_criadas == 0
    assert res.reconciliacao.total_fichas == 0


def test_detecao_duplicados_por_sigla_h1_e_doi_sem_confundir_volumes(tmp_path: Path):
    pasta_livros = tmp_path / "Livros"
    pasta_livros.mkdir()

    (pasta_livros / "Adapt for Planning, Not Just Prediction Optimistic Test-Time World Model Adaptation (OpTTA).md").write_text(
        "# Adapt for Planning, Not Just Prediction: Optimistic Test-Time World Model Adaptation (OpTTA)\n",
        encoding="utf-8",
    )
    (pasta_livros / "Nota_Com_Nome_Curto.md").write_text(
        "# Título Oficial Diferente do Ficheiro\n\n- **DOI:** 10.1000/abc-123\n",
        encoding="utf-8",
    )
    (pasta_livros / "Tratado (Vol. 1).md").write_text(
        "# Tratado (Vol. 1)\n",
        encoding="utf-8",
    )

    agora = datetime(2026, 12, 12, 11, 0, tzinfo=timezone.utc)
    recente = (agora - timedelta(hours=1)).isoformat()

    calibre = SimpleNamespace(
        livros=[
            SimpleNamespace(
                titulo="Tratado (Vol. 2)",
                autores=["Autor A"],
                adicionado_em=recente,
            ),
        ],
        consultar_autor=lambda _nome: SimpleNamespace(encontrado=False),
        consultar_obra=lambda **_kwargs: SimpleNamespace(
            estado="nao_encontrado",
            livro=None,
            candidatos=[],
            outros_livros_autor=[],
        ),
    )
    zotero = SimpleNamespace(
        corresponder=lambda **_kwargs: None,
        entradas=[
            SimpleNamespace(
                titulo="Adapt for Planning, Not just Prediction: Optimistic Test-Time World Model Adaptation",
                autores=["Autor B"],
                item_type="preprint",
                data_adicao=recente,
                doi="",
            ),
            SimpleNamespace(
                titulo="Outro Título Qualquer",
                autores=["Autor C"],
                item_type="journalArticle",
                data_adicao=recente,
                doi="https://doi.org/10.1000/abc-123",
            ),
            SimpleNamespace(
                titulo="Título Oficial Diferente do Ficheiro",
                autores=["Autor D"],
                item_type="journalArticle",
                data_adicao=recente,
                doi="",
            ),
        ]
    )

    core = _criar_core_fake(pasta_livros)
    res = sincronizar_obras_catalogos(
        core=core,
        catalogo_calibre=calibre,
        catalogo_zotero=zotero,
        criar_novas_recentes=True,
        fallback_dias=7,
        dry_run=True,
        caminho_estado=tmp_path / "estado.json",
        agora=agora,
    )

    assert res.ignoradas_existentes == 3
    assert res.novas_criadas == 1
    assert res.fichas_criadas == ["Tratado (Vol. 2).md"]
