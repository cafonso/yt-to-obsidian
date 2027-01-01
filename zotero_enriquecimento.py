from __future__ import annotations

from pathlib import Path
import logging
from typing import Optional

import config
from zotero_catalogo import CatalogoZotero, EntradaZotero

logger = logging.getLogger("yt_obsidian")


def obter_catalogo_zotero_seguro(
    zotero_dir: Path | str | None = None,
    ativado: bool = True,
) -> CatalogoZotero | None:
    """Carrega o catálogo Zotero de forma resiliente, devolvendo None se indisponível."""
    if not ativado:
        return None
    bruto = zotero_dir if zotero_dir is not None else config.ZOTERO_DATA_DIR
    if not bruto:
        logger.debug("Diretório Zotero não configurado, a ignorar.")
        return None
    destino = Path(bruto)
    if not destino.exists():
        logger.debug("Diretório Zotero inexistente, a ignorar: %s", destino)
        return None
    try:
        catalogo = CatalogoZotero(zotero_dir=destino)
        catalogo.carregar()
        return catalogo
    except Exception as exc:
        logger.warning("Catálogo Zotero ignorado por erro: %s", exc)
        return None

def resolver_entrada_zotero(
    catalogo: Optional[CatalogoZotero],
    titulo: str,
    autor_ou_criador: str = "",
    doi: str = "",
) -> Optional[tuple[EntradaZotero, float]]:
    """Procura uma correspondência no catálogo do Zotero para uma obra/artigo."""
    if not catalogo:
        return None
    autores = [autor_ou_criador.strip()] if autor_ou_criador and autor_ou_criador.strip() else None
    return catalogo.corresponder(
        titulo=titulo,
        autores=autores,
        doi=doi or None,
    )


def formatar_seccao_zotero(entrada: EntradaZotero) -> str:
    """Gera o bloco Markdown discreto com metadados do Zotero e acesso ao PDF comentado."""
    linhas: list[str] = ["", "## Zotero", ""]

    tipo_rotulo = {
        "preprint": "Preprint",
        "journalArticle": "Artigo de revista",
        "conferencePaper": "Conferência",
        "webpage": "Página web",
        "blogPost": "Blog",
        "forumPost": "Fórum",
        "magazineArticle": "Artigo de revista",
        "newspaperArticle": "Artigo de jornal",
        "document": "Documento",
    }.get(entrada.item_type, entrada.item_type)

    if tipo_rotulo:
        linhas.append(f"- **Tipo:** {tipo_rotulo}")
    if entrada.autores:
        autores_fmt = ", ".join(entrada.autores[:8])
        if len(entrada.autores) > 8:
            autores_fmt += f" (+{len(entrada.autores) - 8} autores)"
        linhas.append(f"- **Autores:** {autores_fmt}")
    if entrada.data:
        linhas.append(f"- **Data:** {entrada.data}")
    if entrada.doi:
        linhas.append(f"- **DOI:** {entrada.doi}")
    if entrada.url:
        linhas.append(f"- **Link:** [Abrir na web]({entrada.url})")
    if entrada.key:
        linhas.append(
            f"- **Zotero:** [Abrir registo no Zotero](zotero://select/library/items/{entrada.key})"
        )

    uri_pdf = entrada.uri_pdf_principal
    if uri_pdf:
        linhas.append(f"- **PDF (comentários):** [Abrir PDF no Zotero]({uri_pdf})")
    else:
        snapshot = getattr(entrada, "snapshot_principal", None)
        if snapshot is not None:
            partes_snap = [f"[Abrir no Zotero]({snapshot.uri_zotero})"]
            if snapshot.existe_localmente and snapshot.caminho_local:
                uri_local = Path(snapshot.caminho_local).resolve().as_uri()
                partes_snap.append(f"[Abrir no browser]({uri_local})")
            linhas.append(f"- **Snapshot:** {' · '.join(partes_snap)}")

    return "\n".join(linhas) + "\n"