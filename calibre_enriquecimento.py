from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from calibre_catalogo import CatalogoCalibre, EstadoMatch, LivroCalibre


@dataclass
class EnriquecimentoLivro:
    titulo_citado: str
    autores_citados: list[str]
    estado: EstadoMatch
    livro: LivroCalibre | None = None
    candidatos: list[LivroCalibre] = field(default_factory=list)
    outros_livros_autor: list[LivroCalibre] = field(default_factory=list)


def _campo(obj: Any, *nomes: str, default: Any = None) -> Any:
    for nome in nomes:
        val = obj.get(nome) if isinstance(obj, dict) else getattr(obj, nome, None)
        if val is not None:
            return val
    return default


def enriquecer_livros_citados(
    catalogo: CatalogoCalibre,
    obras_citadas: list[Any],
    pessoas_mencionadas: list[Any] | None = None,
    max_candidatos_subtitulo: int = 3,
) -> list[EnriquecimentoLivro]:
    autores_pessoas: list[str] = []
    vistos_p: set[str] = set()
    if pessoas_mencionadas:
        for pessoa in pessoas_mencionadas:
            nome = str(_campo(pessoa, "nome", default="") or "").strip()
            if not nome:
                continue
            chave_p = nome.casefold()
            if chave_p in vistos_p:
                continue
            if not catalogo.consultar_autor(nome).encontrado:
                continue
            vistos_p.add(chave_p)
            autores_pessoas.append(nome)

    out: list[EnriquecimentoLivro] = []
    for obra in obras_citadas:
        if str(_campo(obra, "tipo", default="") or "").strip().lower() != "livro":
            continue
        titulo = str(_campo(obra, "titulo", "nome", default="") or "").strip()
        if not titulo:
            continue

        raw_autores = _campo(obra, "autores", "autor", default=[])
        autores_brutos = (
            [str(a).strip() for a in raw_autores if str(a).strip()]
            if isinstance(raw_autores, list)
            else ([str(raw_autores).strip()] if str(raw_autores or "").strip() else [])
        )
        autores: list[str] = []
        vistos_a: set[str] = set()
        for autor in autores_brutos:
            chave_a = autor.casefold()
            if chave_a not in vistos_a:
                vistos_a.add(chave_a)
                autores.append(autor)

        for ap in autores_pessoas:
            chave_ap = ap.casefold()
            if chave_ap not in vistos_a:
                vistos_a.add(chave_ap)
                autores.append(ap)

        res = catalogo.consultar_obra(
            titulo=titulo,
            autores=autores,
            max_candidatos_subtitulo=max_candidatos_subtitulo,
        )
        outros = [
            lv
            for lv in res.outros_livros_autor
            if res.livro is None or lv.book_id != res.livro.book_id
        ]
        out.append(
            EnriquecimentoLivro(
                titulo_citado=titulo,
                autores_citados=autores,
                estado=res.estado,
                livro=res.livro,
                candidatos=list(res.candidatos),
                outros_livros_autor=outros,
            )
        )
    return out  