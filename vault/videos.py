from __future__ import annotations

import datetime
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from extrator import extrair_id_youtube
import config
from models import AnaliseVideo, VideoCitado
from utils import eh_nome_valido_pessoa, eh_organizacao
from vault.core import (
    _escapar_yaml_str,
    _yaml_lista,
    limpar_nome_ficheiro,
    validar_recursos_externos,
)

if TYPE_CHECKING:
    from vault.core import ObsidianVaultWriter
    
from vault.entidades import _extrair_itens_lista_yaml, _fundir_lista_yaml_no_frontmatter

logger = logging.getLogger("yt_obsidian")


_PADRAO_DATA_DIARIO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _eh_nota_preexistente_compativel(
    caminho: Path,
    *,
    url_atual: str,
    video_id: Optional[str],
) -> bool:
    """Confirma se `caminho` é uma nota antiga do mesmo vídeo (ou livre) segura para absorver."""
    if not caminho.exists() or not caminho.is_file():
        return False
    if _PADRAO_DATA_DIARIO.fullmatch(caminho.stem):
        return False

    try:
        conteudo = caminho.read_text(encoding="utf-8")
    except OSError:
        return False

    match_fm = re.match(r"^---[ \t]*\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)", conteudo)
    if match_fm:
        fm = match_fm.group(1)
        match_tipo = re.search(r'^tipo:\s*"?([^\r\n"]+)"?', fm, re.MULTILINE)
        if match_tipo:
            tipo_val = match_tipo.group(1).strip().casefold()
            if tipo_val and tipo_val != "video":
                return False

        match_url = re.search(r'^url:\s*"?([^\r\n"]+)"?', fm, re.MULTILINE)
        if match_url:
            url_antiga = match_url.group(1).strip()
            if url_antiga:
                vid_antigo = extrair_id_youtube(url_antiga)
                if video_id and vid_antigo:
                    if vid_antigo != video_id:
                        return False
                elif url_atual and url_antiga != url_atual.strip():
                    return False

    return True


def _localizar_nota_preexistente_fora_destino(
    vault_path: Path,
    pasta_videos: Path,
    caminho_destino: Path,
    *,
    nomes_candidatos: List[str],
    url_atual: str,
    video_id: Optional[str],
) -> Optional[Path]:
    """Procura nota pré-existente do mesmo vídeo na raiz do cofre ou em `Videos/` (se destino for subpasta)."""
    pastas_busca: List[Path] = []
    try:
        dest_dir_res = caminho_destino.parent.resolve()
        videos_dir_res = pasta_videos.resolve()
        vault_dir_res = vault_path.resolve()
    except OSError:
        dest_dir_res = caminho_destino.parent
        videos_dir_res = pasta_videos
        vault_dir_res = vault_path

    if dest_dir_res != videos_dir_res and pasta_videos.exists():
        pastas_busca.append(pasta_videos)
    if dest_dir_res != vault_dir_res and vault_path.exists():
        pastas_busca.append(vault_path)

    nomes_unicos: List[str] = []
    vistos_nomes: set[str] = set()
    for nome in nomes_candidatos:
        limpo = (nome or "").strip()
        if limpo and limpo.casefold() not in vistos_nomes:
            vistos_nomes.add(limpo.casefold())
            nomes_unicos.append(limpo)

    for pasta in pastas_busca:
        for nome in nomes_unicos:
            candidato = pasta / f"{nome}.md"
            try:
                if candidato.resolve() == caminho_destino.resolve():
                    continue
            except OSError:
                pass
            if _eh_nota_preexistente_compativel(
                candidato,
                url_atual=url_atual,
                video_id=video_id,
            ):
                return candidato

    return None


def _resolver_caminho_nota_video(
    pasta_videos: Path,
    nome_base: str,
    url_atual: str,
    video_id: Optional[str] = None,
    limite: int = 120,
) -> Path:
    """Devolve o caminho em `Videos/`, evitando sobrescrever a nota de outro vídeo."""
    caminho = pasta_videos / f"{nome_base}.md"
    if not caminho.exists() or not url_atual:
        return caminho

    conteudo_existente = caminho.read_text(encoding="utf-8")
    match_url = re.search(r'^url:\s*"([^"]*)"', conteudo_existente, re.MULTILINE)
    url_existente = match_url.group(1).strip() if match_url else ""

    if not url_existente or url_existente == url_atual.strip():
        return caminho

    sufixo_id = (video_id or "").strip() or "alt"
    rotulo_extra = f" ({sufixo_id})"
    base_desambiguada = f"{nome_base[: max(1, limite - len(rotulo_extra))].rstrip(' .')}{rotulo_extra}"
    return pasta_videos / f"{base_desambiguada}.md"


def _extrair_stem_wikilink(item: str) -> Optional[str]:
    match = re.search(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]", (item or "").strip())
    if not match:
        return None
    stem = match.group(1).strip()
    return stem or None


def construir_grafo_citacoes_cofre(pasta_videos: Path) -> Dict[str, List[str]]:
    """Constrói um mapa `{stem_nota: [stem_citado, ...]}` a partir do YAML das notas em `Videos/`."""
    grafo: Dict[str, List[str]] = {}
    if not pasta_videos.exists():
        return grafo

    for caminho_md in pasta_videos.rglob("*.md"):
        if "Canais" in caminho_md.parts:
            continue
        try:
            texto = caminho_md.read_text(encoding="utf-8")
        except OSError:
            continue
        match_fm = re.match(r"^---\r?\n([\s\S]*?)\r?\n---", texto)
        if not match_fm:
            continue
        itens_raw = _extrair_itens_lista_yaml(match_fm.group(1), "videos_citados")
        if not itens_raw:
            continue
        stems: List[str] = []
        vistos: set[str] = set()
        for raw in itens_raw:
            stem = _extrair_stem_wikilink(raw)
            if stem and stem not in vistos:
                stems.append(stem)
                vistos.add(stem)
        if stems:
            grafo[caminho_md.stem] = stems
    return grafo


def renderizar_arvore_videos_citados(
    stem_raiz: str,
    citacoes_diretas: List[str],
    grafo_cofre: Dict[str, List[str]],
    max_depth: int = 2,
) -> str:
    """Renderiza uma árvore reticular de vídeos citados até `max_depth` níveis.

    Devolve string vazia se `max_depth < 2` ou se nenhum vídeo citado direto possuir
    sub-citações registadas no cofre (evitando duplicar a secção linear de nível 1).
    """
    if max_depth < 2 or not citacoes_diretas:
        return ""

    stems_diretos: List[str] = []
    vistos_diretos: set[str] = set()
    for item in citacoes_diretas:
        stem = _extrair_stem_wikilink(item)
        if stem and stem != stem_raiz and stem not in vistos_diretos:
            stems_diretos.append(stem)
            vistos_diretos.add(stem)

    if not stems_diretos:
        return ""

    # Só renderiza a secção reticular quando existe pelo menos 1 ligação de profundidade >= 2
    tem_nivel_2 = any(
        any(f != stem_raiz for f in grafo_cofre.get(s, []))
        for s in stems_diretos
    )
    if not tem_nivel_2:
        return ""

    linhas: List[str] = [
        "\n---\n\n## 🕸️ Cadeia de Vídeos Citados\n",
        f"\n> Profundidade máxima: `{max_depth}` nível(eis)\n\n",
    ]
    ja_expandidos: set[str] = set()

    def _visitar(stem: str, nivel: int, ancestrais: set[str]) -> None:
        indent = "  " * (nivel - 1)
        if stem in ancestrais:
            linhas.append(f"{indent}- [[{stem}]] *(ciclo)*\n")
            return

        filhos = [f for f in grafo_cofre.get(stem, []) if f != stem]
        if stem in ja_expandidos and filhos:
            linhas.append(f"{indent}- [[{stem}]] *(já listado acima)*\n")
            return

        if nivel >= max_depth:
            if filhos:
                n = len(filhos)
                sufixo = f" *(+{n} referência{'s' if n != 1 else ''} além do nível {max_depth})*"
            else:
                sufixo = ""
            linhas.append(f"{indent}- [[{stem}]]{sufixo}\n")
            return

        linhas.append(f"{indent}- [[{stem}]]\n")
        if filhos:
            ja_expandidos.add(stem)
            novos_ancestrais = ancestrais | {stem}
            for filho in filhos:
                _visitar(filho, nivel + 1, novos_ancestrais)

    for s in stems_diretos:
        _visitar(s, nivel=1, ancestrais={stem_raiz})

    return "".join(linhas)


_PADRAO_SECCAO_CADEIA = re.compile(
    r"(?m)(?:\r?\n---\s*)?\r?\n+##\s+🕸️\s+Cadeia de Vídeos Citados\s*\r?\n[\s\S]*?(?=\r?\n---\s*\r?\n+##\s+|\r?\n##\s+|\Z)"
)
_PADRAO_FIM_VIDEOS_CITADOS = re.compile(
    r"(?m)^##\s+🎬\s+Vídeos Citados / Referenciados\s*\r?\n[\s\S]*?(?=\r?\n---\s*\r?\n+##\s+|\r?\n##\s+|\Z)"
)


def atualizar_cadeias_citacoes_no_cofre(
    pasta_videos: Path,
    max_depth: int = 2,
    escrever_fn=None,
) -> Dict[str, int]:
    """Atualiza a secção '## 🕸️ Cadeia de Vídeos Citados' em todas as notas existentes."""
    stats = {"analisadas": 0, "atualizadas": 0, "com_cadeia": 0}
    if not pasta_videos.exists():
        return stats

    grafo = construir_grafo_citacoes_cofre(pasta_videos)

    for caminho_md in sorted(pasta_videos.rglob("*.md")):
        if "Canais" in caminho_md.parts:
            continue
        try:
            conteudo = caminho_md.read_text(encoding="utf-8")
        except OSError:
            continue

        match_fm = re.match(r"^---\r?\n([\s\S]*?)\r?\n---", conteudo)
        if not match_fm:
            continue
        videos_citados_yaml = _extrair_itens_lista_yaml(match_fm.group(1), "videos_citados")
        if not videos_citados_yaml and "## 🕸️ Cadeia de Vídeos Citados" not in conteudo:
            continue

        stats["analisadas"] += 1
        novo_bloco = renderizar_arvore_videos_citados(
            caminho_md.stem,
            videos_citados_yaml,
            grafo,
            max_depth=max_depth,
        )
        if novo_bloco:
            stats["com_cadeia"] += 1

        sem_cadeia = _PADRAO_SECCAO_CADEIA.sub("", conteudo).rstrip() + "\n"
        if novo_bloco:
            match_vc = _PADRAO_FIM_VIDEOS_CITADOS.search(sem_cadeia)
            if match_vc:
                pos = match_vc.end()
                atualizado = (
                    sem_cadeia[:pos].rstrip()
                    + "\n"
                    + novo_bloco
                    + ("\n" + sem_cadeia[pos:].lstrip("\r\n") if sem_cadeia[pos:].strip() else "")
                )
            else:
                atualizado = sem_cadeia.rstrip() + "\n" + novo_bloco
        else:
            atualizado = sem_cadeia

        if atualizado != conteudo:
            if escrever_fn is not None:
                escrever_fn(caminho_md, atualizado)
            else:
                caminho_md.write_text(atualizado, encoding="utf-8")
            stats["atualizadas"] += 1

    return stats


class VideosWriter:
    """Responsável pela criação de notas de vídeo individuais e resolução de vídeos citados."""

    def __init__(self, core: ObsidianVaultWriter):
        self.core = core

    def resolver_video_citado(
        self,
        video: VideoCitado,
        historico: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, Optional[str]]:
        hist = historico or {}
        raw_ref = (video.url_ou_id or "").strip()
        vid_id = extrair_id_youtube(raw_ref) if raw_ref else None

        if not vid_id and raw_ref:
            match_youtu_be = re.search(r"youtu\.be/([A-Za-z0-9_-]+)", raw_ref)
            match_watch = re.search(r"[?&]v=([A-Za-z0-9_-]+)", raw_ref)
            if match_youtu_be:
                vid_id = match_youtu_be.group(1)
            elif match_watch:
                vid_id = match_watch.group(1)
            elif re.fullmatch(r"[A-Za-z0-9_-]{6,20}", raw_ref):
                vid_id = raw_ref

        if vid_id and vid_id in hist:
            entrada = hist[vid_id]
            nota_caminho = entrada.get("nota") if isinstance(entrada, dict) else None
            if nota_caminho:
                stem = Path(nota_caminho).stem
                return f"[[{stem}]]", stem

        titulo = (video.titulo_ou_assunto or "").strip()
        if raw_ref.startswith(("http://", "https://")):
            return f"[{titulo}]({raw_ref})", None
        return titulo, None

    def renderizar_seccao_videos_citados(
        self,
        videos_citados: List[VideoCitado],
        historico: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, List[str]]:
        """Devolve (bloco_markdown, links_wikilink_resolvidos)."""
        if not videos_citados:
            return "", []

        linhas = ["\n---\n\n## 🎬 Vídeos Citados / Referenciados\n"]
        links_resolvidos: List[str] = []

        for v in videos_citados:
            rotulo, stem_existente = self.core._resolver_video_citado(v, historico)
            if stem_existente:
                links_resolvidos.append(f"[[{stem_existente}]]")

            canal_raw = (v.canal_ou_orador or "").strip()
            if canal_raw and eh_nome_valido_pessoa(canal_raw):
                canal_fmt = f" por [[{limpar_nome_ficheiro(canal_raw)}]]"
            elif canal_raw and eh_organizacao(canal_raw):
                canal_fmt = f" por [[{limpar_nome_ficheiro(canal_raw)}]]"
            elif canal_raw:
                canal_fmt = f" ({canal_raw})"
            else:
                canal_fmt = ""

            contexto_fmt = f" — _{v.contexto.strip()}_" if (v.contexto and v.contexto.strip()) else ""
            linhas.append(f"- **{rotulo}**{canal_fmt}{contexto_fmt}\n")

        return "".join(linhas), links_resolvidos

    def salvar_video(
        self,
        dados_video: Dict[str, Any],
        analise: AnaliseVideo,
        data_leitura: str | None = None,
        enriquecimentos_obras: Optional[Dict[str, Any]] = None,
        pasta_destino: Optional[Path] = None,
        nome_nota: Optional[str] = None,
        prefixo_nota: Optional[str] = None,
        registar_diario: bool = True,
        caminho_destino_resumo: Optional[Path] = None,
        profundidade_citacoes: Optional[int] = None,
    ) -> Path:
        """Cria a nota principal do vídeo e dispara a criação/atualização de todas as entidades conectadas."""
        if not data_leitura:
            data_leitura = datetime.date.today().isoformat()

        titulo_nota = nome_nota or analise.titulo_sugerido or dados_video.get("titulo", "Video")
        if prefixo_nota and not nome_nota:
            nome_base = limpar_nome_ficheiro(f"{prefixo_nota}{titulo_nota}")
        else:
            nome_base = limpar_nome_ficheiro(titulo_nota)
        url_video = (dados_video.get("url") or "").strip()
        vid_id = extrair_id_youtube(url_video) if url_video else None

        pasta_base_video = Path(pasta_destino) if pasta_destino is not None else self.core.pasta_videos
        caminho_video = _resolver_caminho_nota_video(
            pasta_base_video,
            nome_base=nome_base,
            url_atual=url_video,
            video_id=vid_id,
        )
        video_wikilink = f"[[{caminho_video.stem}]]"

        pessoas_validas, organizacoes_todas = self.core._extrair_entidades_base(
            analise.pessoas, analise.organizacoes
        )

        pessoas_links = [f"[[{limpar_nome_ficheiro(p.nome)}]]" for p in pessoas_validas]
        obras_links = [f"[[{limpar_nome_ficheiro(o.titulo)}]]" for o in analise.obras]
        temas_links = [f"[[{limpar_nome_ficheiro(t)}]]" for t in analise.temas]
        artefactos_links = [f"[[{limpar_nome_ficheiro(a.nome)}]]" for a in analise.artefactos]
        organizacoes_links = [f"[[{limpar_nome_ficheiro(o)}]]" for o in organizacoes_todas]

        videos_citados = getattr(analise, "videos_citados", []) or []
        historico_atual = self.core._carregar_historico_vault()
        bloco_videos_citados, videos_citados_links = self.core._renderizar_seccao_videos_citados(
            videos_citados,
            historico_atual,
        )
       
        conteudo_existente: Optional[str] = None
        data_leitura_final = data_leitura
        if caminho_video.exists():
            conteudo_existente = caminho_video.read_text(encoding="utf-8")
            match = re.search(
                r'^data_leitura:\s*"?([0-9]{4}-[0-9]{2}-[0-9]{2})"?',
                conteudo_existente,
                re.MULTILINE,
            )
            if match:
                data_leitura_final = match.group(1)

        nomes_candidatos_antigos = [
            nome_base,
            limpar_nome_ficheiro(titulo_nota),
        ]
        titulo_original_video = (dados_video.get("titulo") or "").strip()
        if titulo_original_video:
            nomes_candidatos_antigos.append(limpar_nome_ficheiro(titulo_original_video))

        nota_preexistente_externa = _localizar_nota_preexistente_fora_destino(
            self.core.vault_path,
            self.core.pasta_videos,
            caminho_video,
            nomes_candidatos=nomes_candidatos_antigos,
            url_atual=url_video,
            video_id=vid_id,
        )
        conteudo_externo: Optional[str] = None
        if nota_preexistente_externa is not None:
            conteudo_externo = nota_preexistente_externa.read_text(encoding="utf-8")
            if conteudo_existente is None:
                match_ext = re.search(
                    r'^data_leitura:\s*"?([0-9]{4}-[0-9]{2}-[0-9]{2})"?',
                    conteudo_externo,
                    re.MULTILINE,
                )
                if match_ext:
                    data_leitura_final = match_ext.group(1)

        frontmatter = (
            "---\n"
            "tipo: video\n"
            f'titulo: "{_escapar_yaml_str(dados_video.get("titulo"))}"\n'
            f'canal: "{_escapar_yaml_str(dados_video.get("canal"))}"\n'
            f'data_publicacao: "{_escapar_yaml_str(dados_video.get("data"))}"\n'
            f'data_leitura: "{_escapar_yaml_str(data_leitura_final)}"\n'
            f'url: "{_escapar_yaml_str(dados_video.get("url"))}"\n'
            "tags:\n"
            "  - video/youtube\n"
            + _yaml_lista("temas", temas_links)
            + _yaml_lista("pessoas", pessoas_links)
            + _yaml_lista("obras", obras_links)
            + _yaml_lista("videos_citados", videos_citados_links)
            + _yaml_lista("artefactos", artefactos_links)
            + _yaml_lista("organizacoes", organizacoes_links)
            + "---\n"
        )
        


        nota = frontmatter + (
            f"# {analise.titulo_sugerido}\n\n"
            f"> 📺 **Canal:** [{dados_video.get('canal')}]({dados_video.get('canal_url', '')})  \n"
            f"> 📅 **Data:** {dados_video.get('data')}  \n"
            f"> 🔗 **Ver no YouTube:** [{dados_video.get('url')}]({dados_video.get('url')})\n\n"
            "---\n\n"
            "## 📝 Resumo Executivo\n"
            f"{analise.resumo_executivo}\n\n"
            "---\n\n"
            "## 💡 Principais Takeaways\n"
        )

        
        for takeaway in analise.takeaways_principais:
            nota += f"- {takeaway}\n"

        if analise.metricas_e_numeros:
            nota += "\n---\n\n## 📊 Métricas & Números Chave\n"
            for metrica in analise.metricas_e_numeros:
                nota += f"- {metrica}\n"

        if analise.tensoes_e_riscos:
            nota += "\n---\n\n## ⚠️ Tensões, Riscos & Mitos Desmontados\n"
            for tensao in analise.tensoes_e_riscos:
                nota += f"- {tensao}\n"

        if analise.agenda_e_previsoes:
            nota += "\n---\n\n## 📅 Agenda & Previsões Futuras\n"
            for item in analise.agenda_e_previsoes:
                nota += f"- {item}\n"

        nota += "\n---\n\n## 👤 Pessoas Mencionadas\n"
        if pessoas_validas:
            for p in pessoas_validas:
                nota += f"- **[[{limpar_nome_ficheiro(p.nome)}]]**: {p.papel_ou_bio}\n"
        else:
            nota += "_Nenhuma figura pública ou especialista identificado com nome completo._\n"

        nota += "\n---\n\n## 📚 Livros, Artigos & Papers Citados\n"
        if analise.obras:
            for o in analise.obras:
                autores_fmt = (
                    ", ".join(f"[[{limpar_nome_ficheiro(a)}]]" for a in o.autores)
                    if o.autores
                    else "Autor desconhecido"
                )
                contexto_fmt = f" — _{o.contexto}_" if o.contexto else ""
                nota += f"- **[[{limpar_nome_ficheiro(o.titulo)}]]** ({o.tipo}) por {autores_fmt}{contexto_fmt}\n"
        else:
            nota += "_Nenhum livro ou artigo citado explicitamente._\n"

        if bloco_videos_citados:
            nota += bloco_videos_citados
            max_depth = (
                profundidade_citacoes
                if profundidade_citacoes is not None
                else getattr(config, "PROFUNDIDADE_CITACOES_PADRAO", 2)
            )
            if videos_citados_links and max_depth >= 2:
                grafo_citacoes = construir_grafo_citacoes_cofre(self.core.pasta_videos)
                bloco_cadeia = renderizar_arvore_videos_citados(
                    caminho_video.stem,
                    videos_citados_links,
                    grafo_citacoes,
                    max_depth=max_depth,
                )
                if bloco_cadeia:
                    nota += bloco_cadeia

        if organizacoes_todas:
            nota += "\n---\n\n## 🏢 Organizações & Entidades\n"
            for org in organizacoes_todas:
                nota += f"- [[{limpar_nome_ficheiro(org)}]]\n"

        if analise.artefactos:
            nota += "\n---\n\n## 🧩 Artefactos (Modelos, Frameworks, Ferramentas, Hardware...)\n"
            for a in analise.artefactos:
                fabricante = f" — _{a.fabricante_ou_autor}_" if a.fabricante_ou_autor else ""
                desc = f": {a.descricao}" if a.descricao else ""
                nota += f"- **[[{limpar_nome_ficheiro(a.nome)}]]** (`{a.subtipo}`){fabricante}{desc}\n"

        if analise.recursos_e_links:
            if self.core.validar_links:
                logger.info("    🌐 A verificar disponibilidade dos links externos...")
            recursos_verificados = validar_recursos_externos(
                analise.recursos_e_links, ativar=self.core.validar_links
            )
            nota += "\n---\n\n## 🔗 Links & Recursos Mencionados\n"
            for recurso in recursos_verificados:
                nota += f"- {recurso}\n"

        if analise.capitulos:
            nota += "\n---\n\n## ⏱️ Capítulos / Linha Temporal\n"
            for cap in analise.capitulos:
                nota += f"- {cap}\n"

        nota += "\n---\n\n## 🏷️ Temas Abordados\n"
        for t in analise.temas:
            nota += f"- [[{limpar_nome_ficheiro(t)}]]\n"
            
        conteudos_para_fundir = [
            c for c in (conteudo_existente, conteudo_externo) if c is not None
        ]
        if conteudos_para_fundir:
            from vault.core import _extrair_conteudo_preexistente

            seccoes_preservadas: List[str] = []
            chaves_vistas: set[str] = set()

            for conteudo_antigo in conteudos_para_fundir:
                match_fm = re.match(
                    r"^---[ \t]*\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)",
                    conteudo_antigo,
                )
                if match_fm:
                    fm_antigo = match_fm.group(1)
                    for chave in (
                        "temas",
                        "pessoas",
                        "obras",
                        "videos_citados",
                        "artefactos",
                        "organizacoes",
                    ):
                        antigos = _extrair_itens_lista_yaml(fm_antigo, chave)
                        if antigos:
                            nota = _fundir_lista_yaml_no_frontmatter(nota, chave, antigos)

                for sec in _extrair_conteudo_preexistente(conteudo_antigo):
                    chave_sec = re.sub(r"\s+", " ", sec).casefold()
                    if chave_sec not in chaves_vistas:
                        chaves_vistas.add(chave_sec)
                        seccoes_preservadas.append(sec)

            if seccoes_preservadas:
                nota = nota.rstrip() + "\n\n---\n\n" + "\n\n---\n\n".join(seccoes_preservadas) + "\n"

        self.core._escrever_atomico(caminho_video, nota)

        if nota_preexistente_externa is not None:
            try:
                nota_preexistente_externa.unlink()
                logger.info(
                    "    📦 Nota pré-existente absorvida de '%s' para '%s'.",
                    nota_preexistente_externa,
                    caminho_video,
                )
            except OSError as exc:
                logger.warning(
                    "    ⚠️ Nota fundida em '%s', mas não foi possível remover a antiga '%s': %s",
                    caminho_video,
                    nota_preexistente_externa,
                    exc,
                )

        if caminho_destino_resumo is not None:
            # Reaproveita o mesmo bloco de metadados do diário, mas grava no MOC do grupo
            self.core.atualizar_resumo_no_moc(
                dados_video,
                video_wikilink,
                caminho_moc=caminho_destino_resumo,
                data_leitura=data_leitura_final,
                video_id=vid_id,
            )
        elif registar_diario:
            self.core.atualizar_nota_diaria(
                dados_video,
                video_wikilink,
                analise,
                data_leitura_final,
            )
        

        self.core._persistir_entidades_relacionadas(
            nota_wikilink=video_wikilink,
            pessoas_validas=pessoas_validas,
            obras=analise.obras,
            temas=analise.temas,
            organizacoes_todas=organizacoes_todas,
            artefactos=analise.artefactos,
            videos_citados=videos_citados,
            enriquecimentos_obras=enriquecimentos_obras,
            
        )
        canal_video = (dados_video.get("canal") or "").strip()
        if canal_video and hasattr(self.core, "canais"):
            self.core.canais.atualizar_canal(canal_video)

        return caminho_video