"""Gestão especializada de notas diárias (`YYYY-MM-DD.md`) e resumos agregados em MOCs."""

from __future__ import annotations

import datetime
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional

if TYPE_CHECKING:
    from models import AnaliseVideo
    from vault.core import ObsidianVaultWriter

logger = logging.getLogger("yt_obsidian")


class DiarioWriter:
    """Responsável pela formatação e escrita de blocos de resumo no diário e em MOCs."""

    def __init__(self, core: ObsidianVaultWriter):
        self.core = core

    @staticmethod
    def inserir_antes_resenha(conteudo: str, bloco_novo: str) -> str | None:
        """Insere bloco_novo antes da secção '# Resenha do dia' preservando separadores anteriores."""
        match = re.search(r"(#\s+Resenha do [Dd]ia)", conteudo)
        if not match:
            return None

        idx = match.start()
        antes = conteudo[:idx].rstrip("\n")
        resenha = conteudo[idx:]
        if antes:
            return f"{antes}\n\n{bloco_novo}\n\n{resenha}"
        return f"{bloco_novo}\n\n{resenha}"

    @staticmethod
    def formatar_entrada_diario(
        dados_video: Dict[str, Any],
        video_wikilink: str,
        data_leitura: str,
    ) -> str:
        """Gera o bloco de entrada no diário exatamente no formato personalizado do utilizador."""
        canal_id = dados_video.get("canal_id")
        canal_str = f"{dados_video.get('canal')} (ID: {canal_id})" if canal_id else dados_video.get("canal")
        descricao = (dados_video.get("descricao") or "").strip()

        return (
            "===========================\n"
            f"# {video_wikilink}\n"
            "=== METADADOS DO VÍDEO ===\n"
            f"Título: {dados_video.get('titulo')}\n"
            f"Canal: {canal_str}\n"
            f"Data de Publicação: {dados_video.get('data')}\n"
            f"Data de Leitura: {data_leitura}\n"
            f"Link: {dados_video.get('url')}\n\n"
            "--- Descrição ---\n"
            f"{descricao}\n"
        )

    @staticmethod
    def encontrar_padrao_bloco_moc(
        texto: str,
        video_wikilink: str,
        video_id: Optional[str] = None,
    ) -> Optional[re.Pattern[str]]:
        if video_id:
            padrao_legado = re.compile(
                rf"<!--\s*yt-colecao-resumo:inicio\s+id={re.escape(video_id)}\s*-->[\s\S]*?"
                rf"<!--\s*yt-colecao-resumo:fim\s+id={re.escape(video_id)}\s*-->",
                re.MULTILINE,
            )
            if padrao_legado.search(texto):
                return padrao_legado

            padrao_por_id = re.compile(
                rf"(?m)^===========================\s*\r?\n"
                rf"# [^\r\n]+\r?\n"
                rf"=== METADADOS DO VÍDEO ===[\s\S]*?"
                rf"Link:\s*[^\r\n]*{re.escape(video_id)}[^\r\n]*[\s\S]*?"
                rf"(?=\r?\n===========================\s*$|\r?\n---\s*\r?\n+##\s+|\Z)"
            )
            if padrao_por_id.search(texto):
                return padrao_por_id

        padrao_por_link = re.compile(
            rf"(?m)^===========================\s*\r?\n"
            rf"# {re.escape(video_wikilink)}\s*\r?\n"
            rf"=== METADADOS DO VÍDEO ===[\s\S]*?"
            rf"(?=\r?\n===========================\s*$|\r?\n---\s*\r?\n+##\s+|\Z)"
        )
        if padrao_por_link.search(texto):
            return padrao_por_link
        return None

    def atualizar_resumo_no_moc(
        self,
        dados_video: Dict[str, Any],
        video_wikilink: str,
        caminho_moc: Path,
        data_leitura: Optional[str] = None,
        video_id: Optional[str] = None,
    ) -> None:
        """Faz upsert do bloco de metadados do vídeo na secção 'Resumos dos Vídeos' do MOC."""
        if not data_leitura:
            data_leitura = datetime.date.today().isoformat()

        caminho_alvo = Path(caminho_moc)
        bloco_novo = self.formatar_entrada_diario(dados_video, video_wikilink, data_leitura).strip()

        if caminho_alvo.exists():
            conteudo = caminho_alvo.read_text(encoding="utf-8")
            padrao_bloco = self.encontrar_padrao_bloco_moc(conteudo, video_wikilink, video_id)
            if padrao_bloco is not None:
                novo_conteudo = padrao_bloco.sub(lambda _m: bloco_novo, conteudo, count=1)
                self.core._escrever_atomico(caminho_alvo, novo_conteudo)
                logger.info(
                    f"    ✓ {caminho_alvo.name} atualizado (upsert resumo {video_id or video_wikilink}).\n"
                )
                return

            if "## 🗂️ Resumos dos Vídeos" not in conteudo:
                novo_conteudo = (
                    conteudo.rstrip()
                    + f"\n\n---\n\n## 🗂️ Resumos dos Vídeos\n\n{bloco_novo}\n"
                )
            else:
                novo_conteudo = conteudo.rstrip() + f"\n\n{bloco_novo}\n"

            self.core._escrever_atomico(caminho_alvo, novo_conteudo)
            logger.info(f"    ✓ {caminho_alvo.name} atualizado com o novo bloco de metadados.\n")
        else:
            corpo = f"## 🗂️ Resumos dos Vídeos\n\n{bloco_novo}\n"
            self.core._escrever_atomico(caminho_alvo, corpo)
            logger.info(f"    ✓ {caminho_alvo.name} criado com o bloco de metadados.\n")

    def atualizar_nota_diaria(
        self,
        dados_video: Dict[str, Any],
        video_wikilink: str,
        analise: AnaliseVideo,
        data_leitura: Optional[str] = None,
        caminho_destino: Optional[Path] = None,
        marcador_id: Optional[str] = None,
    ) -> None:
        """Regista o bloco do vídeo no diário (YYYY-MM-DD.md).

        Se `caminho_destino` for indicado, delega para `atualizar_resumo_no_moc`.
        """
        if caminho_destino is not None:
            self.atualizar_resumo_no_moc(
                dados_video,
                video_wikilink,
                caminho_moc=caminho_destino,
                data_leitura=data_leitura,
                video_id=marcador_id,
            )
            return

        if not data_leitura:
            data_leitura = datetime.date.today().isoformat()

        caminho_diario = self.core.vault_path / f"{data_leitura}.md"
        bloco_novo = self.formatar_entrada_diario(dados_video, video_wikilink, data_leitura).strip()

        if caminho_diario.exists():
            conteudo = caminho_diario.read_text(encoding="utf-8")

            if video_wikilink in conteudo:
                logger.info(
                    f"    ⏭️ Diário {data_leitura}.md já contém {video_wikilink}; a manter entrada existente.\n"
                )
                return

            novo_conteudo = self.inserir_antes_resenha(conteudo, bloco_novo)
            if novo_conteudo is not None:
                self.core._escrever_atomico(caminho_diario, novo_conteudo)
                logger.info(
                    f"    ✓ Diário {data_leitura}.md atualizado com o bloco de metadados antes da resenha.\n"
                )
                return

            novo_conteudo = conteudo.rstrip() + f"\n\n{bloco_novo}\n"
            self.core._escrever_atomico(caminho_diario, novo_conteudo)
            logger.info(f"    ✓ Diário {data_leitura}.md atualizado com o novo bloco de metadados.\n")
        else:
            self.core._escrever_atomico(caminho_diario, bloco_novo + "\n")
            logger.info(f"    ✓ Diário {data_leitura}.md criado com o bloco de metadados.\n")
