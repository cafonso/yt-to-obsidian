from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from calibre_enriquecimento import enriquecer_livros_citados
from vault.entidades import (
    EntidadesWriter,
    _extrair_itens_lista_yaml,
)
from zotero_catalogo import CatalogoZotero
from zotero_enriquecimento import formatar_seccao_zotero, resolver_entrada_zotero

if TYPE_CHECKING:
    from calibre_catalogo import CatalogoCalibre
    from vault.core import ObsidianVaultWriter

logger = logging.getLogger("yt_obsidian")


@dataclass
class ResultadoReconciliacaoObras:
    total_fichas: int = 0
    atualizadas: int = 0
    sem_alteracoes: int = 0
    matches_calibre: int = 0
    matches_zotero: int = 0
    dry_run: bool = False
    fichas_alteradas: list[str] = field(default_factory=list)


def _extrair_titulo_nota(conteudo: str, fallback: str) -> str:
    """Extrai o primeiro título H1 (`# ...`) da nota ou usa o fallback."""
    match = re.search(r"(?m)^#\s+(.+?)\s*$", conteudo)
    if match:
        return match.group(1).strip()
    return fallback.strip()


def _extrair_tipo_yaml(conteudo: str) -> str:
    """Extrai o campo `tipo` do frontmatter YAML, se existir."""
    match_fm = re.match(r"^---\n([\s\S]*?)\n---(?:\n|$)", conteudo)
    if not match_fm:
        return ""
    match_tipo = re.search(r"(?m)^tipo\s*:\s*(.+?)\s*$", match_fm.group(1))
    if not match_tipo:
        return ""
    valor = match_tipo.group(1).strip()
    if len(valor) >= 2 and ((valor[0] == valor[-1] == '"') or (valor[0] == valor[-1] == "'")):
        valor = valor[1:-1]
    return valor.strip().lower()


def _extrair_autores_nota(conteudo: str) -> list[str]:
    """Extrai nomes limpos de autores a partir do frontmatter YAML (`[[Autor]]` -> `Autor`)."""
    match_fm = re.match(r"^---\n([\s\S]*?)\n---(?:\n|$)", conteudo)
    if not match_fm:
        return []
    brutos = _extrair_itens_lista_yaml(match_fm.group(1), "autores")
    autores: list[str] = []
    for item in brutos:
        limpo = item.strip()
        if limpo.startswith("[[") and limpo.endswith("]]"):
            limpo = limpo[2:-2]
        if "|" in limpo:
            limpo = limpo.split("|", 1)[0]
        limpo = limpo.strip()
        if limpo and limpo not in autores:
            autores.append(limpo)
    return autores


def _aplicar_seccao_zotero_idempotente(conteudo: str, seccao_zotero: str) -> str:
    """Insere ou substitui o bloco `## Zotero` sem tocar noutras secções ou notas manuais."""
    bloco = seccao_zotero.strip()
    if not bloco:
        return conteudo
    if re.search(r"(?m)^## Zotero\s*$", conteudo):
        return (
            re.sub(
                r"(?ms)^## Zotero\s*\n.*?(?=\n## |\n---|\Z)",
                bloco,
                conteudo,
                count=1,
            ).rstrip()
            + "\n"
        )
    return conteudo.rstrip() + "\n\n" + bloco + "\n"


def reconciliar_obras_existentes(
    core: ObsidianVaultWriter,
    catalogo_calibre: CatalogoCalibre | None = None,
    catalogo_zotero: CatalogoZotero | None = None,
    dry_run: bool = False,
) -> ResultadoReconciliacaoObras:
    """Reconcilia notas `.md` já existentes em `pasta_livros` com Calibre e Zotero."""
    resumo = ResultadoReconciliacaoObras(dry_run=dry_run)
    pasta = getattr(core, "pasta_livros", None)
    if not pasta or not Path(pasta).is_dir():
        return resumo

    writer = EntidadesWriter(core)
    ficheiros = sorted(Path(pasta).glob("*.md"))
    resumo.total_fichas = len(ficheiros)

    for caminho in ficheiros:
        original = caminho.read_text(encoding="utf-8")
        atualizado = original

        titulo = _extrair_titulo_nota(original, fallback=caminho.stem)
        tipo = _extrair_tipo_yaml(original)
        autores = _extrair_autores_nota(original)

        # 1. Calibre (tipicamente para fichas de livros quando há catálogo carregado)
        if catalogo_calibre is not None and tipo in ("", "livro"):
            obra_consulta: dict[str, Any] = {
                "tipo": "livro",
                "titulo": titulo,
                "autores": autores,
            }
            enriquecimentos = enriquecer_livros_citados(
                catalogo=catalogo_calibre,
                obras_citadas=[obra_consulta],
            )
            if enriquecimentos:
                enq = enriquecimentos[0]
                if enq.estado == "encontrado" and enq.livro is not None:
                    resumo.matches_calibre += 1
                bloco_calibre = writer._formatar_bloco_calibre(enq)
                if bloco_calibre:
                    atualizado = writer._atualizar_seccao_bloco(
                        atualizado, "### 📚 Calibre", bloco_calibre
                    )

        # 2. Zotero (artigos, preprints, conferências ou qualquer obra presente no Zotero)
        if catalogo_zotero is not None:
            resultado_zotero = resolver_entrada_zotero(
                catalogo=catalogo_zotero,
                titulo=titulo,
                autor_ou_criador=autores[0] if autores else "",
            )
            if resultado_zotero:
                entrada_zotero, _score = resultado_zotero
                resumo.matches_zotero += 1
                seccao_zotero = formatar_seccao_zotero(entrada_zotero)
                atualizado = _aplicar_seccao_zotero_idempotente(atualizado, seccao_zotero)

        if atualizado != original:
            resumo.atualizadas += 1
            resumo.fichas_alteradas.append(caminho.name)
            if not dry_run:
                core._escrever_atomico(caminho, atualizado)
        else:
            resumo.sem_alteracoes += 1

    return resumo