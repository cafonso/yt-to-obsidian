from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from vault.core import (
    _escapar_yaml_str,
    _extrair_seccoes_manuais,
    _yaml_lista,
    limpar_nome_ficheiro,
)

if TYPE_CHECKING:
    from vault.core import ObsidianVaultWriter

logger = logging.getLogger("yt_obsidian")

_SECCOES_GERADAS_CANAL = {
    "📺 Vídeos do Canal",
}


def _extrair_frontmatter_simples(conteudo: str) -> Dict[str, str]:
    """Extrai pares chave/valor simples do frontmatter YAML sem dependências externas."""
    match = re.match(r"^---[ \t]*\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)", conteudo)
    if not match:
        return {}

    dados: Dict[str, str] = {}
    for linha in match.group(1).splitlines():
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", linha.strip())
        if not m:
            continue
        chave = m.group(1).strip()
        valor = m.group(2).strip()
        if len(valor) >= 2 and valor[0] == '"' and valor[-1] == '"':
            valor = valor[1:-1].replace('\\"', '"').replace("\\\\", "\\")
        elif len(valor) >= 2 and valor[0] == "'" and valor[-1] == "'":
            valor = valor[1:-1].replace("''", "'")
        dados[chave] = valor.strip()
    return dados


class CanaisWriter:
    """Gera e atualiza notas-índice por canal em `Videos/Canais/` a partir das notas de vídeo."""

    def __init__(self, core: ObsidianVaultWriter):
        self.core = core
        self.pasta_canais = self.core.pasta_videos / "Canais"

    def _recolher_videos_por_canal(self) -> Dict[str, Dict[str, Any]]:
        """Agrupa notas `.md` de `pasta_videos` por nome normalizado do canal."""
        canais: Dict[str, Dict[str, Any]] = {}
        if not self.core.pasta_videos.exists():
            return canais

        pasta_canais_resolvida = self.pasta_canais.resolve()

        for caminho in sorted(self.core.pasta_videos.glob("*.md")):
            if not caminho.is_file():
                continue
            if caminho.resolve().parent == pasta_canais_resolvida:
                continue

            conteudo = caminho.read_text(encoding="utf-8")
            fm = _extrair_frontmatter_simples(conteudo)
            if fm.get("tipo") and fm.get("tipo") != "video":
                continue

            canal_nome = (fm.get("canal") or "").strip()
            if not canal_nome or canal_nome.casefold() == "desconhecido":
                continue

            chave = canal_nome.casefold()
            grupo = canais.setdefault(
                chave,
                {
                    "nome": canal_nome,
                    "url": (fm.get("url") or "").strip(),
                    "videos": [],
                },
            )
            if len(canal_nome) > len(grupo["nome"]):
                grupo["nome"] = canal_nome

            m_h1 = re.search(r"(?m)^#\s+(.+?)\s*$", conteudo)
            titulo = (m_h1.group(1).strip() if m_h1 else "") or fm.get("titulo") or caminho.stem
            data_pub = (fm.get("data_publicacao") or "").strip()
            url_video = (fm.get("url") or "").strip()

            grupo["videos"].append(
                {
                    "stem": caminho.stem,
                    "titulo": titulo,
                    "data": data_pub,
                    "url": url_video,
                }
            )

        return canais

    def _renderizar_indice_canal(
        self,
        nome_canal: str,
        videos: List[Dict[str, str]],
        conteudo_existente: Optional[str] = None,
    ) -> str:
        """Constrói o Markdown do índice de um canal preservando secções manuais."""
        videos_ordenados = sorted(
            videos,
            key=lambda item: (
                item.get("data") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", item.get("data") or "") else "0000-00-00",
                item.get("titulo") or "",
                item.get("stem") or "",
            ),
            reverse=True,
        )

        links_videos = [f"[[{v['stem']}]]" for v in videos_ordenados if v.get("stem")]

        frontmatter = (
            "---\n"
            "tipo: indice_canal\n"
            f'canal: "{_escapar_yaml_str(nome_canal)}"\n'
            f"total_videos: {len(links_videos)}\n"
            "tags:\n"
            "  - canal/indice\n"
            + _yaml_lista("videos", links_videos)
            + "---\n"
        )

        linhas = [
            frontmatter,
            f"# {nome_canal}\n\n",
            f"> 📺 **Canal:** {nome_canal}  \n",
            f"> 🎬 **Vídeos registados no cofre:** {len(links_videos)}\n\n",
            "---\n\n",
            "## 📺 Vídeos do Canal\n",
        ]

        if videos_ordenados:
            for v in videos_ordenados:
                wikilink = f"[[{v['stem']}]]"
                data_fmt = f" — `{v['data']}`" if v.get("data") and v["data"] != "Desconhecida" else ""
                linhas.append(f"- {wikilink}{data_fmt}\n")
        else:
            linhas.append("_Nenhum vídeo registado para este canal._\n")

        nota = "".join(linhas)

        if conteudo_existente:
            manuais = [
                sec
                for sec in _extrair_seccoes_manuais(conteudo_existente)
                if sec.splitlines()[0][3:].strip() not in _SECCOES_GERADAS_CANAL
            ]
            if manuais:
                nota = nota.rstrip() + "\n\n---\n\n" + "\n\n---\n\n".join(manuais) + "\n"

        return nota

    def atualizar_canal(self, nome_canal: Optional[str]) -> Optional[Path]:
        """Atualiza (ou cria) a nota-índice do canal indicado a partir das notas existentes."""
        canal_limpo = (nome_canal or "").strip()
        if not canal_limpo or canal_limpo.casefold() == "desconhecido":
            return None

        self.pasta_canais.mkdir(parents=True, exist_ok=True)
        canais = self._recolher_videos_por_canal()
        grupo = canais.get(canal_limpo.casefold())
        if not grupo:
            return None

        nome_final = grupo["nome"]
        caminho_indice = self.pasta_canais / f"{limpar_nome_ficheiro(nome_final)}.md"
        conteudo_existente = (
            caminho_indice.read_text(encoding="utf-8") if caminho_indice.exists() else None
        )
        conteudo_novo = self._renderizar_indice_canal(
            nome_canal=nome_final,
            videos=grupo["videos"],
            conteudo_existente=conteudo_existente,
        )
        self.core._escrever_atomico(caminho_indice, conteudo_novo)
        return caminho_indice

    def atualizar_todos_canais(self) -> List[Path]:
        """Regenera os índices de todos os canais presentes nas notas de vídeo."""
        self.pasta_canais.mkdir(parents=True, exist_ok=True)
        canais = self._recolher_videos_por_canal()
        caminhos: List[Path] = []
        for chave in sorted(canais.keys()):
            caminho = self.atualizar_canal(canais[chave]["nome"])
            if caminho is not None:
                caminhos.append(caminho)
        return caminhos