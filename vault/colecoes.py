from __future__ import annotations

import datetime
import logging
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Dict, List, Literal, Optional, cast

from models import ColecaoMOC, ItemColecao
from vault.core import (
    _escapar_yaml_str,
    _extrair_seccoes_manuais,
    _yaml_lista,
    limpar_nome_ficheiro,
)

if TYPE_CHECKING:
    from vault.core import ObsidianVaultWriter

logger = logging.getLogger("yt_obsidian")

def construir_colecao_moc(
    dados_playlist: Dict[str, Any],
    tipo_colecao: str = "playlist",
    nome: Optional[str] = None,
    codigo_pasta: Optional[str] = None,
    prefixo_item: Optional[str] = None,
    bonus_ultimos: int = 0,
    rotulo_bonus: str = "Bónus",
    tags_extra: Optional[List[str]] = None,
) -> ColecaoMOC:
    """Converte o dicionário de `extrair_playlist` num `ColecaoMOC` pronto para o writer."""
    itens_brutos = dados_playlist.get("itens") or []
    total = len(itens_brutos)
    limite_bonus = max(0, total - max(0, bonus_ultimos)) if bonus_ultimos > 0 else total

    itens_modelo: List[ItemColecao] = []
    for idx, bruto in enumerate(itens_brutos, start=1):
        eh_bonus = idx > limite_bonus
        itens_modelo.append(
            ItemColecao(
                ordem=int(bruto.get("ordem") or idx),
                video_id=bruto.get("video_id"),
                titulo=bruto.get("titulo") or f"Item {idx}",
                url=bruto.get("url") or "",
                duracao_segundos=bruto.get("duracao_segundos"),
                data_publicacao=bruto.get("data_publicacao"),
                e_bonus=eh_bonus,
                rotulo_bonus=rotulo_bonus if eh_bonus else None,
                estado="pendente",
            )
        )

    nome_efetivo = (nome or "").strip() or dados_playlist.get("titulo") or "Coleção"

    return ColecaoMOC(
        colecao_id=str(dados_playlist.get("colecao_id") or nome_efetivo),
        tipo_colecao=cast(Literal["playlist", "disciplina", "serie"], tipo_colecao),
        nome=nome_efetivo,
        codigo_pasta=(codigo_pasta or "").strip() or None,
        prefixo_item=(prefixo_item or "").strip() or None,
        canal_ou_origem=dados_playlist.get("canal"),
        canal_url=dados_playlist.get("canal_url"),
        url_colecao=dados_playlist.get("url_colecao"),
        descricao=dados_playlist.get("descricao") or "",
        itens=itens_modelo,
        tags_extra=list(tags_extra or []),
    )

_PADRAO_MARCADOR_LINHA = re.compile(
    r"(?m)^<!--\s*yt-colecao-resumo:(?:inicio|fim)\s+id=([^\s>]+)\s*-->\s*\r?\n?"
)
_PADRAO_SECCAO_RESUMOS = re.compile(
    r"(?m)^(?:---\s*\r?\n+)?##\s+🗂️\s+Resumos dos Vídeos\s*\r?\n?"
)
_PADRAO_BLOCO_DIARIO = re.compile(
    r"(?m)(?=^===========================\s*$)"
)
_PADRAO_ID_LINK = re.compile(
    r"(?m)^Link:\s*https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\r\n]*?v=|shorts/|embed/)|youtu\.be/)([A-Za-z0-9_-]+)"
)
_PADRAO_WIKILINK_CABECALHO = re.compile(r"(?m)^#\s+\[\[([^\]|]+)(?:\|[^\]]+)?\]\]\s*$")


def _extrair_video_id_de_bloco(bloco: str) -> Optional[str]:
    match_link = _PADRAO_ID_LINK.search(bloco)
    if match_link:
        return match_link.group(1)
    match_wiki = _PADRAO_WIKILINK_CABECALHO.search(bloco)
    if match_wiki:
        return f"stem:{match_wiki.group(1).strip()}"
    return None


def _extrair_blocos_resumo_colecao(texto: str) -> tuple[str, dict[str, str]]:
    """Separa a secção 'Resumos dos Vídeos' e os respetivos blocos sem marcadores HTML."""
    blocos: dict[str, str] = {}

    # Se existirem blocos com marcadores HTML legados fora/dentro da secção, limpa-os.
    matches_seccao = list(_PADRAO_SECCAO_RESUMOS.finditer(texto))
    if not matches_seccao:
        return texto, blocos

    primeira_pos = matches_seccao[0].start()
    texto_antes = texto[:primeira_pos]
    texto_resumos = texto[primeira_pos:]

    # Remove cabeçalhos repetidos de '## 🗂️ Resumos dos Vídeos' e marcadores HTML legados
    texto_resumos_limpo = _PADRAO_SECCAO_RESUMOS.sub("", texto_resumos)
    texto_resumos_limpo = _PADRAO_MARCADOR_LINHA.sub("", texto_resumos_limpo)

    for parte in _PADRAO_BLOCO_DIARIO.split(texto_resumos_limpo):
        bloco = parte.strip()
        if not bloco or "=== METADADOS DO VÍDEO ===" not in bloco:
            continue
        vid_id = _extrair_video_id_de_bloco(bloco)
        if vid_id:
            blocos[vid_id] = bloco

    return texto_antes.rstrip() + "\n", blocos
    

class ColecoesWriter:
    """Geração e atualização idempotente de MOCs, ligações e registos no diário para coleções."""

    def __init__(self, core: ObsidianVaultWriter):
        self.core = core
        
    _ICONES_ESTADO = {
        "processado": "✅",
        "pendente": "⏳",
        "ignorado": "⏭️",
        "erro": "❌",
    }

    def _formatar_duracao(self, segundos: Optional[int]) -> str:
        if not segundos or segundos <= 0:
            return "-"
        minutos, seg = divmod(int(segundos), 60)
        horas, min_restantes = divmod(minutos, 60)
        if horas > 0:
            return f"{horas}h{min_restantes:02d}m"
        return f"{minutos}m"

    def _formatar_link_item(self, colecao: ColecaoMOC, item: ItemColecao) -> str:
        stem = item.stem_nota or self.formatar_stem_item(colecao, item)
        if item.estado == "processado":
            return f"[[{stem}]]"
        rotulo_estado = "em erro" if item.estado == "erro" else item.estado
        return f"*{item.titulo} ({rotulo_estado})* [🔗]({item.url})"

    def _renderizar_moc(
        self,
        colecao: ColecaoMOC,
        principais: List[ItemColecao],
        bonus: List[ItemColecao],
        processados: int,
        data_primeira: str,
        data_atualizacao: str,
        seccoes_manuais: List[str],
    ) -> str:
        slug_nome = limpar_nome_ficheiro(colecao.nome).lower().replace(" ", "-")
        slug_tipo = limpar_nome_ficheiro(colecao.tipo_colecao).lower()
        tags_base = [
            "colecao/moc",
            f"colecao/{slug_tipo}",
            f"{slug_tipo}/{slug_nome}",
        ]
        tags_todas = list(dict.fromkeys(tags_base + (colecao.tags_extra or [])))

        frontmatter = (
            "---\n"
            "tipo: colecao_moc\n"
            f'tipo_colecao: "{_escapar_yaml_str(colecao.tipo_colecao)}"\n'
            f'colecao: "{_escapar_yaml_str(colecao.nome)}"\n'
            f'colecao_id: "{_escapar_yaml_str(colecao.colecao_id)}"\n'
            f'codigo_pasta: "{_escapar_yaml_str(colecao.codigo_pasta or "")}"\n'
            f'canal: "{_escapar_yaml_str(colecao.canal_ou_origem or "")}"\n'
            f'url_colecao: "{_escapar_yaml_str(colecao.url_colecao or "")}"\n'
            f"total_itens: {len(colecao.itens)}\n"
            f"itens_processados: {processados}\n"
            f"itens_bonus: {len(bonus)}\n"
            f'data_primeira_leitura: "{_escapar_yaml_str(data_primeira)}"\n'
            f'data_atualizacao: "{_escapar_yaml_str(data_atualizacao)}"\n'
            + _yaml_lista("tags", tags_todas)
            + "---\n"
        )

        linhas_meta: List[str] = []
        if colecao.canal_ou_origem:
            if colecao.canal_url:
                linhas_meta.append(
                    f"> 📺 **Canal / Origem:** [{colecao.canal_ou_origem}]({colecao.canal_url})  "
                )
            else:
                linhas_meta.append(f"> 📺 **Canal / Origem:** {colecao.canal_ou_origem}  ")
        if colecao.url_colecao:
            linhas_meta.append(f"> 🔗 **Coleção:** [Ver no YouTube]({colecao.url_colecao})  ")
        linhas_meta.append(
            f"> 📊 **Progresso:** `{processados}/{len(colecao.itens)}` processados (`{len(bonus)}` bónus)"
        )

        bloco_desc = f"\n{colecao.descricao.strip()}\n" if colecao.descricao else ""

        tabela = (
            "## 🎯 Sequência Principal\n\n"
            "| # | Duração | Estado | Vídeo / Aula |\n"
            "|---|---|---|---|\n"
        )
        for item in principais:
            icone = self._ICONES_ESTADO.get(item.estado, "•")
            dur = self._formatar_duracao(item.duracao_segundos)
            link_item = self._formatar_link_item(colecao, item)
            tabela += f"| {item.ordem:02d} | `{dur}` | {icone} | {link_item} |\n"

        seccao_bonus = ""
        if bonus:
            seccao_bonus = "\n---\n\n## 🎁 Bónus e Complementares\n\n"
            for item in bonus:
                icone = self._ICONES_ESTADO.get(item.estado, "•")
                link_item = self._formatar_link_item(colecao, item)
                rotulo = item.rotulo_bonus or "Bónus"
                seccao_bonus += f"- {icone} {link_item} — *{rotulo}*\n"

        nota = (
            frontmatter
            + f"# 📚 {colecao.nome}\n\n"
            + "\n".join(linhas_meta)
            + "\n"
            + bloco_desc
            + "\n---\n\n"
            + tabela
            + seccao_bonus
        )

        if seccoes_manuais:
            nota = nota.rstrip() + "\n\n---\n\n" + "\n\n---\n\n".join(seccoes_manuais) + "\n"

        return nota

    def atualizar_diario_colecao(
        self,
        colecao: ColecaoMOC,
        moc_wikilink: str,
        processados: int,
        total: int,
        data_leitura: str,
        ja_existia_moc: bool = False,
        modo: str = "auto",
        pasta_nome: Optional[str] = None,
    ) -> None:
        caminho_diario = self.core.vault_path / f"{data_leitura}.md"
        pasta_ref = pasta_nome or self.nome_base_moc(colecao)
        cabecalho_moc = f"# {moc_wikilink}"

        if modo == "auto":
            etiqueta_modo = "Continuação" if ja_existia_moc else "Início"
        elif modo == "continuacao":
            etiqueta_modo = "Continuação"
        elif modo == "reprocessamento":
            etiqueta_modo = "Reprocessamento"
        else:
            etiqueta_modo = modo.capitalize()

        bloco_novo = (
            "===========================\n"
            f"{cabecalho_moc} — {etiqueta_modo}\n"
            "=== METADADOS DA COLEÇÃO ===\n"
            f"Coleção: {moc_wikilink} ({colecao.tipo_colecao})\n"
            f"Estado da Sessão: {etiqueta_modo}\n"
            f"Canal / Origem: {colecao.canal_ou_origem or '-'}\n"
            f"Data de Leitura: {data_leitura}\n"
            f"Progresso Integrado: {processados}/{total} itens na subpasta `{pasta_ref}/`\n"
            f"Link da Coleção: {colecao.url_colecao or '-'}\n"
        )

        if caminho_diario.exists():
            conteudo = caminho_diario.read_text(encoding="utf-8")

            # Já existe entrada desta MOC neste mesmo dia: não duplicar o bloco
            if cabecalho_moc in conteudo:
                linha_atualizacao = (
                    f"- [{etiqueta_modo} {data_leitura}] Progresso: `{processados}/{total}` em {moc_wikilink}\n"
                )
                if linha_atualizacao.strip() not in conteudo:
                    novo_conteudo = conteudo.rstrip() + "\n" + linha_atualizacao
                    self.core._escrever_atomico(caminho_diario, novo_conteudo)
                return

            novo_conteudo = self.core._inserir_antes_resenha(conteudo, bloco_novo)
            if novo_conteudo is not None:
                self.core._escrever_atomico(caminho_diario, novo_conteudo)
                return

            novo_conteudo = conteudo.rstrip() + f"\n\n{bloco_novo}\n"
            self.core._escrever_atomico(caminho_diario, novo_conteudo)
        else:
            self.core._escrever_atomico(caminho_diario, bloco_novo + "\n")
    
    def vincular_nota_individual(
        self,
        caminho_nota: Path,
        colecao: ColecaoMOC,
        item: ItemColecao,
    ) -> Path:
        if not caminho_nota.exists():
            return caminho_nota

        moc_wikilink = f"[[{self.nome_base_moc(colecao)}]]"
        conteudo = caminho_nota.read_text(encoding="utf-8")

        campos_colecao = {
            "colecao": f'"{_escapar_yaml_str(moc_wikilink)}"',
            "tipo_colecao": f'"{_escapar_yaml_str(colecao.tipo_colecao)}"',
            "ordem_colecao": str(item.ordem),
            "bonus_colecao": "true" if item.e_bonus else "false",
        }

        if conteudo.startswith("---\n"):
            fim_fm = conteudo.find("\n---", 4)
            if fim_fm != -1:
                fm_bloco = conteudo[4:fim_fm]
                linhas_fm = fm_bloco.splitlines()
                chaves_a_atualizar = set(campos_colecao.keys())
                linhas_filtradas = [
                    ln for ln in linhas_fm
                    if not any(ln.startswith(f"{chave}:") for chave in chaves_a_atualizar)
                ]
                for chave, valor in campos_colecao.items():
                    linhas_filtradas.append(f"{chave}: {valor}")
                novo_fm = "---\n" + "\n".join(linhas_filtradas) + "\n---"
                novo_conteudo = novo_fm + conteudo[fim_fm + 4 :]
                self.core._escrever_atomico(caminho_nota, novo_conteudo)

        return caminho_nota    

    def obter_pasta_colecao(self, colecao: ColecaoMOC) -> Path:
        base_pasta = colecao.codigo_pasta or colecao.nome
        pasta = self.core.pasta_videos / limpar_nome_ficheiro(base_pasta)
        pasta.mkdir(parents=True, exist_ok=True)
        return pasta

    def nome_base_moc(self, colecao: ColecaoMOC) -> str:
        return limpar_nome_ficheiro(colecao.codigo_pasta or colecao.nome)

    def formatar_stem_item(self, colecao: ColecaoMOC, item: ItemColecao) -> str:
        tema_limpo = limpar_nome_ficheiro(item.titulo)
        if colecao.prefixo_item:
            prefixo = limpar_nome_ficheiro(colecao.prefixo_item)
            stem = f"{prefixo} {item.ordem:02d} - {tema_limpo}"
        else:
            stem = f"{item.ordem:02d} - {tema_limpo}"
        return stem[:130] if len(stem) > 130 else stem


    
    def salvar_ou_atualizar_moc(
        self,
        colecao: ColecaoMOC,
        data_leitura: Optional[str] = None,
        modo_diario: str = "auto",  # "auto" | "continuacao" | "reprocessamento"
        registar_diario: bool = True,
    ) -> Path:
        
        
        hoje = data_leitura or datetime.date.today().isoformat()
        pasta = self.obter_pasta_colecao(colecao)
        caminho_moc = pasta / f"{self.nome_base_moc(colecao)}.md"

        ja_existia = caminho_moc.exists()
        seccoes_manuais: List[str] = []
        blocos_resumo: dict[str, str] = {}
        data_primeira = hoje
        if ja_existia:
            existente = caminho_moc.read_text(encoding="utf-8")
            texto_sem_blocos, blocos_resumo = _extrair_blocos_resumo_colecao(existente)
            seccoes_manuais = _extrair_seccoes_manuais(texto_sem_blocos)
            match_fm = re.match(r"^---\n([\s\S]*?)\n---", existente)
            if match_fm:
                match_data = re.search(
                    r'^data_primeira_leitura:\s*"?([0-9]{4}-[0-9]{2}-[0-9]{2})"?',
                    match_fm.group(1),
                    re.MULTILINE,
                )
                if match_data:
                    data_primeira = match_data.group(1)       
            
        principais = sorted([i for i in colecao.itens if not i.e_bonus], key=lambda x: x.ordem)
        bonus = sorted([i for i in colecao.itens if i.e_bonus], key=lambda x: x.ordem)
        processados = sum(1 for i in colecao.itens if i.estado == "processado")

        conteudo = self._renderizar_moc(
            colecao=colecao,
            principais=principais,
            bonus=bonus,
            processados=processados,
            data_primeira=data_primeira,
            data_atualizacao=hoje,
            seccoes_manuais=seccoes_manuais,

        )
        if blocos_resumo:
            ids_ordenados = [i.video_id for i in colecao.itens if i.video_id]
            ids_vistos: set[str] = set()
            blocos_ordenados: List[str] = []

            for vid_id in ids_ordenados:
                if vid_id in blocos_resumo and vid_id not in ids_vistos:
                    blocos_ordenados.append(blocos_resumo[vid_id])
                    ids_vistos.add(vid_id)

            for vid_id, bloco in blocos_resumo.items():
                if vid_id not in ids_vistos:
                    blocos_ordenados.append(bloco)

            seccao_resumos = "## 🗂️ Resumos dos Vídeos\n\n" + "\n\n".join(blocos_ordenados)
            conteudo = conteudo.rstrip() + f"\n\n---\n\n{seccao_resumos}\n"

        self.core._escrever_atomico(caminho_moc, conteudo)

        if registar_diario:
            self.atualizar_diario_colecao(
                colecao=colecao,
                moc_wikilink=f"[[{caminho_moc.stem}]]",
                processados=processados,
                total=len(colecao.itens),
                data_leitura=hoje,
                ja_existia_moc=ja_existia,
                modo=modo_diario,
                pasta_nome=pasta.name,
            )

        return caminho_moc