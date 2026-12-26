from __future__ import annotations
# vault\core.py
import asyncio
import concurrent.futures
import datetime
import logging
import re
from pathlib import Path
import os
import tempfile
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional

if TYPE_CHECKING:
    from zotero_catalogo import CatalogoZotero


import config
from models import (
    AgendaScout,
    AnaliseVideo,
    ArtefactoIA,
    ObraCitada,
    PalestraAnalise,
    PessoaMencionada,
    SessaoScout,
    VideoCitado,
)
from utils import (
    eh_nome_valido_pessoa,
    eh_organizacao,
    verificar_link_ativo,
)

logger = logging.getLogger("yt_obsidian")

_RESERVADOS_WINDOWS = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}


def _escapar_yaml_str(valor: Any) -> str:
    """Escapa aspas e quebras de linha para valores em aspas duplas no YAML."""
    texto = "" if valor is None else str(valor)
    return texto.replace("\\", "\\\\").replace('"', '\\"').replace("\r\n", " ").replace("\n", " ")


def _yaml_lista(chave: str, valores: List[str], indent: int = 0) -> str:
    """Gera uma lista em bloco YAML (`chave: []` se vazia) para evitar `[[[X]]]`."""
    prefixo = " " * indent
    if not valores:
        return f"{prefixo}{chave}: []\n"
    linhas = [f"{prefixo}{chave}:"]
    for v in valores:
        linhas.append(f'{prefixo}  - "{_escapar_yaml_str(v)}"')
    return "\n".join(linhas) + "\n"


def _sanitizar_blockquote(texto: Optional[str]) -> str:
    """Garante que blocos de citação multi-linha mantêm `> ` sem duplicar prefixos."""
    if not texto:
        return ""
    linhas = []
    for linha in str(texto).splitlines():
        linha_limpa = linha.lstrip()
        if linha_limpa.startswith(">"):
            linha_limpa = linha_limpa[1:].lstrip()
        linhas.append(f"> {linha_limpa}" if linha_limpa else ">")
    return "\n".join(linhas)


def _correr_async(coro):
    """Executa uma coroutine de forma segura mesmo com um event loop ativo."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    def _runner():
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_runner).result()


_PADRAO_MARCADOR_CAPITULO = re.compile(
    r"\b(?:chapter|cap[íi]tulo|cap\.?)\s*[-:#]?\s*(\d+[a-zA-Z0-9._-]*)\b",
    re.IGNORECASE,
)
_PADRAO_MARCADOR_PARTE = re.compile(
    r"\b(?:part|parte|pt\.?)\s*[-:#]?\s*(\d+[a-zA-Z0-9._-]*)\b",
    re.IGNORECASE,
)
_PADRAO_MARCADOR_EPISODIO = re.compile(
    r"\b(?:episode|epis[óo]dio|ep\.?)\s*[-:#]?\s*(\d+[a-zA-Z0-9._-]*)\b",
    re.IGNORECASE,
)


def _extrair_marcador_sequencia(texto: str) -> Optional[str]:
    """Extrai abreviatura limpa (sem '#') para capítulo, parte ou episódio, se existir."""
    for padrao, prefixo in (
        (_PADRAO_MARCADOR_CAPITULO, "Cap."),
        (_PADRAO_MARCADOR_PARTE, "Parte"),
        (_PADRAO_MARCADOR_EPISODIO, "Ep."),
    ):
        match = padrao.search(texto)
        if match:
            numero = match.group(1).strip("._-")
            return f"{prefixo} {numero}"
    return None


_CHARS_CONTROLE_RE = re.compile(r"[\x00-\x1f\x7f]")
_CHARS_INVALIDOS_WINDOWS_RE = re.compile(r'[<>:"/\\|?*]')
_CHARS_COLCHETES_OBSIDIAN_RE = re.compile(r"[\[\]]")


def _sanitizar_nome_obsidian(texto: str) -> str:
    """Normaliza caracteres inválidos no Windows e os que quebram `[[wikilinks]]` no Obsidian."""
    limpo = _CHARS_CONTROLE_RE.sub("", texto or "")
    limpo = _CHARS_INVALIDOS_WINDOWS_RE.sub("", limpo)
    # Colchetes quebram [[wikilinks]] no Obsidian: substituir por separador legível.
    limpo = _CHARS_COLCHETES_OBSIDIAN_RE.sub(" - ", limpo)
    # `#` cria âncora de cabeçalho e `^`/`~` são sintaxe especial no Obsidian.
    limpo = limpo.replace("#", "").replace("^", "-").replace("~", "-")
    limpo = re.sub(r"\s+", " ", limpo).strip()
    limpo = re.sub(r"\s+-(?:\s+-)+\s+", " - ", limpo)
    limpo = re.sub(r"^(?:-\s+)+|(?:\s+-)+$", "", limpo).strip()
    return limpo.rstrip(" .")


def _finalizar_nome_ficheiro(candidato: str, limite: int = 120) -> str:
    """Aplica sanitização final, reservados do Windows e limite máximo de caracteres."""
    limpo = _sanitizar_nome_obsidian(candidato)
    if limpo.upper() in _RESERVADOS_WINDOWS:
        limpo = f"_{limpo}"
    limpo = (limpo[:limite]).rstrip(" .")
    limpo = re.sub(r"(?:\s+-)+$", "", limpo).rstrip(" .")
    return limpo or "Nota"

_URL_COM_TIL_RE = re.compile(r"(?:https?://|calibre://)\S*~\S*", re.IGNORECASE)


def _sanitizar_til_conteudo(conteudo: str) -> str:
    """Substitui '~' por '-' no texto das notas, preservando URLs que contenham '~'."""
    if "~" not in conteudo:
        return conteudo

    urls_preservadas: list[str] = []

    def _guardar_url(match: re.Match[str]) -> str:
        urls_preservadas.append(match.group(0))
        return f"__URL_TIL_PLACEHOLDER_{len(urls_preservadas) - 1}__"

    texto_protegido = _URL_COM_TIL_RE.sub(_guardar_url, conteudo)
    texto_limpo = texto_protegido.replace("~", "-")

    for idx, url in enumerate(urls_preservadas):
        texto_limpo = texto_limpo.replace(f"__URL_TIL_PLACEHOLDER_{idx}__", url)

    return texto_limpo

def limpar_nome_ficheiro(nome: str, limite: int = 120) -> str:
    """
    Remove caracteres inválidos e normaliza nomes de ficheiros no Windows e Obsidian
    (incluindo `[`, `]`, `#`, `^`, `|` e `~` que quebram `[[wikilinks]]`).
    Quando o nome excede `limite` caracteres, preserva marcadores de capítulo/parte/episódio
    (ex.: 'Cap. 4', 'Parte 2', 'Ep. 7') sem recorrer a '#'.
    """
    nome_limpo = _sanitizar_nome_obsidian(nome)

    if not nome_limpo:
        return "Nota"

    if len(nome_limpo) <= limite:
        return _finalizar_nome_ficheiro(nome_limpo, limite=limite)

    marcador = _extrair_marcador_sequencia(nome_limpo)
    if marcador:
        sufixo = f" - {marcador}"
        orcamento_base = max(1, limite - len(sufixo))
        base_cortada = nome_limpo[:orcamento_base].rstrip(" -–—.,:")
        # Evita duplicar o marcador no final se já aparece no fim da base cortada
        if not base_cortada.lower().endswith(marcador.lower()):
            combinado = f"{base_cortada}{sufixo}" if base_cortada else marcador
            return _finalizar_nome_ficheiro(combinado, limite=limite)

    return _finalizar_nome_ficheiro(nome_limpo, limite=limite)


def _obter_verificador_link():
    """Permite monkeypatch tanto em `vault_writer` como em `vault.core` nos testes."""
    import sys

    vw_mod = sys.modules.get("vault_writer")
    if vw_mod is not None and hasattr(vw_mod, "verificar_link_ativo"):
        return vw_mod.verificar_link_ativo
    return verificar_link_ativo


async def _validar_lista_recursos_async(
    recursos: List[str],
    timeout: float = 3.5,
    max_concorrencia: int = 10,
) -> List[str]:
    """Verifica todos os URLs de cada recurso em paralelo com limite de concorrência."""
    if not recursos:
        return []

    semaforo = asyncio.Semaphore(max_concorrencia)
    verificador = _obter_verificador_link()

    async def _validar_url(url: str) -> bool:
        async with semaforo:
            try:
                return await asyncio.to_thread(verificador, url, timeout)
            except Exception:
                return False

    async def processar_item(recurso: str) -> str:
        urls = re.findall(r"https?://[^\s\]\)]+", recurso)
        if not urls:
            return recurso

        urls_limpos = [u.rstrip(".,;:") for u in urls]
        resultados = await asyncio.gather(*(_validar_url(u) for u in urls_limpos))
        if all(resultados):
            return recurso

        inativos = [u for u, ok in zip(urls_limpos, resultados) if not ok]
        sufixo = " ⚠️ *(Link possivelmente inativo: " + ", ".join(inativos) + ")*"
        return f"{recurso}{sufixo}"

    return await asyncio.gather(*(processar_item(r) for r in recursos))


def validar_recursos_externos(recursos: List[str], ativar: bool = True) -> List[str]:
    """Ponto de entrada síncrono para validar links externos de forma segura."""
    if not recursos or not ativar:
        return recursos
    try:
        return _correr_async(_validar_lista_recursos_async(recursos))
    except Exception as exc:
        logger.warning("Validação de links falhou, a devolver originais: %s", exc)
        return recursos

_SECCOES_GERADAS_PADRAO = {
    "📝 Resumo Executivo",
    "📝 Resumo da Palestra",
    "💡 Principais Takeaways",
    "📊 Métricas & Números Chave",
    "⚠️ Tensões, Riscos & Mitos Desmontados",
    "⚠️ Tensões & Limitações",
    "📅 Agenda & Previsões Futuras",
    "📅 Previsões & Futuro",
    "👤 Pessoas Mencionadas",
    "📚 Livros, Artigos & Papers Citados",
    "🎬 Vídeos Citados / Referenciados",
    "🕸️ Cadeia de Vídeos Citados",
    "🏢 Organizações & Entidades",
    "🏢 Organizações Citadas",
    "🧩 Artefactos (Modelos, Frameworks, Ferramentas, Hardware...)",
    "🧩 Artefactos & Ferramentas",
    "🔗 Links & Recursos Mencionados",
    "🔗 Recursos & Links",
    "⏱️ Capítulos / Linha Temporal",
    "🏷️ Temas Abordados",
    "🏷️ Temas",
}

_SECCOES_MOC_GERADAS = {
    "🎯 Sequência Principal",
    "🎁 Bónus e Complementares",
    "🗂️ Resumos dos Vídeos",
}
def _extrair_seccoes_manuais(conteudo: str) -> List[str]:
    """Extrai secções H2 (`## ...`) do ficheiro existente que não são geradas automaticamente."""
    corpo = re.sub(r"^---\r?\n[\s\S]*?\r?\n---\r?\n?", "", conteudo, count=1)
    partes = re.split(r"(?m)^(?=##\s+)", corpo)

    geradas_norm = {
        re.sub(r"\s+", " ", s).strip().casefold()
        for s in (_SECCOES_GERADAS_PADRAO | _SECCOES_MOC_GERADAS)
    }

    manuais: List[str] = []
    vistos: set[str] = set()

    for parte in partes:
        parte_limpa = parte.strip()
        if not parte_limpa.startswith("## "):
            continue

        titulo = parte_limpa.splitlines()[0][3:].strip()
        titulo_norm = re.sub(r"\s+", " ", titulo).casefold()

        # Ignora secções geradas (exatas ou com sufixo/prefixo residual)
        if (
            titulo_norm in geradas_norm
            or "sequência principal" in titulo_norm
            or "bónus e complementares" in titulo_norm
            or "resumos dos vídeos" in titulo_norm
        ):
            continue

        # Remove separadores `---` soltos no início/fim da secção
        corpo_sec = re.sub(r"(?:\n---\s*)+$", "", parte_limpa).strip()
        corpo_sec = re.sub(r"^(?:---\s*\n)+", "", corpo_sec).strip()
        if not corpo_sec:
            continue

        chave = re.sub(r"\s+", " ", corpo_sec).casefold()
        if chave in vistos:
            continue
        vistos.add(chave)
        manuais.append(corpo_sec)

    return manuais


def _extrair_conteudo_preexistente(
    conteudo: str,
    *,
    rotulo_seccao: str = "## 📝 Notas Pré-existentes",
) -> List[str]:
    """Extrai conteúdo manual/pré-existente de uma nota para anexar após a estrutura atual.

    - Se a nota já contém secções geradas automaticamente (`_SECCOES_GERADAS_PADRAO`),
      devolve apenas as secções H2 manuais (`_extrair_seccoes_manuais`).
    - Se a nota não contém secções geradas (ex.: nota antiga livre com `###`, texto solto
      ou imagens), preserva também o corpo pré-existente sob `rotulo_seccao`.
    """
    corpo = re.sub(r"^---[ \t]*\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)", "", conteudo, count=1).strip()
    if not corpo:
        return []

    geradas_norm = {
        re.sub(r"\s+", " ", s).strip().casefold()
        for s in (_SECCOES_GERADAS_PADRAO | _SECCOES_MOC_GERADAS)
    }

    partes = re.split(r"(?m)^(?=##\s+)", corpo)
    tem_seccao_gerada = False
    for parte in partes:
        parte_limpa = parte.strip()
        if parte_limpa.startswith("## "):
            titulo = parte_limpa.splitlines()[0][3:].strip()
            titulo_norm = re.sub(r"\s+", " ", titulo).casefold()
            if (
                titulo_norm in geradas_norm
                or "sequência principal" in titulo_norm
                or "bónus e complementares" in titulo_norm
                or "resumos dos vídeos" in titulo_norm
            ):
                tem_seccao_gerada = True
                break

    manuais = _extrair_seccoes_manuais(conteudo)
    if tem_seccao_gerada:
        return manuais

    # Nota antiga sem estrutura gerada pela app: preserva também conteúdo livre / H3 antes de qualquer H2
    preambulo = ""
    if partes and not partes[0].strip().startswith("## "):
        preambulo = re.sub(r"(?:\n---\s*)+$", "", partes[0].strip()).strip()
        preambulo = re.sub(r"^(?:---\s*\n)+", "", preambulo).strip()

    resultado: List[str] = []
    if preambulo:
        resultado.append(f"{rotulo_seccao}\n\n{preambulo}")
    resultado.extend(manuais)
    return resultado


class ObsidianVaultWriter:
    """Orquestrador central de escrita no Obsidian, delegando por domínio para especialistas."""

    def __init__(
        self,
        vault_path: str = config.DEFAULT_VAULT_PATH,
        validar_links: bool = True,
        biblioteca_calibre: Optional[config.BibliotecaCalibreConfig] = None,
        catalogo_zotero: Optional[CatalogoZotero] = None,
    ):
        from vault.canais import CanaisWriter
        from vault.conferencias import ConferenciasWriter
        from vault.entidades import EntidadesWriter
        from vault.videos import VideosWriter
        

        self.vault_path = Path(vault_path)
        self.validar_links = validar_links
        self.biblioteca_calibre = biblioteca_calibre or config.BIBLIOTECA_CALIBRE_PADRAO
        self.pasta_videos = self.vault_path / config.PASTA_VIDEOS
        self.pasta_pessoas = self.vault_path / config.PASTA_PESSOAS
        self.pasta_livros = self.vault_path / config.PASTA_LIVROS
        self.pasta_temas = self.vault_path / config.PASTA_TEMAS
        self.pasta_artefactos = self.vault_path / config.PASTA_ARTEFACTOS
        self.pasta_organizacoes = self.vault_path / config.PASTA_ORGANIZACOES
        
        self.catalogo_zotero = catalogo_zotero

        for pasta in [
            self.pasta_videos,
            self.pasta_pessoas,
            self.pasta_livros,
            self.pasta_temas,
            self.pasta_artefactos,
            self.pasta_organizacoes,
        ]:
            pasta.mkdir(parents=True, exist_ok=True)

        self.entidades = EntidadesWriter(self)
        self.videos = VideosWriter(self)
        self.conferencias = ConferenciasWriter(self)
        self.canais = CanaisWriter(self)

        logger.info(
            "Vault inicializado | vault_path=%s | pasta_videos=%s",
            self.vault_path.resolve(),
            self.pasta_videos.resolve(),
        )


    def _escrever_atomico(self, caminho: Path, conteudo: str) -> None:
        """Escreve um ficheiro UTF-8 de forma atómica no mesmo sistema de ficheiros."""
        caminho.parent.mkdir(parents=True, exist_ok=True)
        conteudo_limpo = _sanitizar_til_conteudo(conteudo)
        tmp_path: Optional[Path] = None
        
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=caminho.parent,
                prefix=f".{caminho.stem}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(conteudo_limpo)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())

            # No Windows, o Obsidian/indexador/cloud sync pode bloquear brevemente o ficheiro alvo.
            ultimo_erro: Optional[PermissionError] = None
            for tentativa in range(5):
                try:
                    os.replace(tmp_path, caminho)
                    ultimo_erro = None
                    break
                except PermissionError as exc:
                    ultimo_erro = exc
                    if tentativa < 4:
                        time.sleep(0.15 * (tentativa + 1))

            if ultimo_erro is not None:
                try:
                    caminho.write_text(conteudo_limpo, encoding="utf-8")
                except OSError:
                    raise ultimo_erro
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass     

                    
    def _inserir_antes_resenha(self, conteudo: str, bloco_novo: str) -> str | None:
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

    def _adicionar_link_se_nao_existir(self, conteudo: str, seccao_titulo: str, novo_link: str) -> str:
        """Adiciona um item a uma secção do Markdown se ele ainda não estiver presente."""
        if novo_link in conteudo:
            return conteudo

        if seccao_titulo in conteudo:
            padrao = re.escape(seccao_titulo) + r"\n+"
            def substituicao(_m):
                return f"{seccao_titulo}\n- {novo_link}\n"
            novo_conteudo, count = re.subn(padrao, substituicao, conteudo, count=1)
            if count > 0:
                return novo_conteudo

        return conteudo.rstrip() + f"\n\n{seccao_titulo}\n- {novo_link}\n"

    def _carregar_historico_vault(self) -> Dict[str, Any]:
        """Carrega o histórico associado a este cofre, se existir."""
        from servicos import carregar_historico, resolver_caminho_historico as _resolver_caminho_historico

        caminho_hist = _resolver_caminho_historico(Path(self.vault_path).resolve())
        if not caminho_hist.exists():
            return {}
        return carregar_historico(caminho_hist) or {}

    def _extrair_entidades_base(self, pessoas: List[PessoaMencionada], organizacoes: List[str]):
        """Filtra pessoas válidas e promove organizações detetadas na lista de pessoas."""
        pessoas_validas = [p for p in pessoas if eh_nome_valido_pessoa(p.nome)]
        organizacoes_extra = {p.nome.strip() for p in pessoas if eh_organizacao(p.nome)}
        organizacoes_todas = list(
            {*[o.strip() for o in organizacoes if o and o.strip()], *organizacoes_extra}
        )
        return pessoas_validas, organizacoes_todas
        
    def _obter_catalogo_calibre(self) -> Optional[Any]:
        """Carrega o catálogo Calibre configurado para o writer, devolvendo None em caso de erro."""
        try:
            from calibre_catalogo import obter_catalogo_calibre, resolver_caminho_catalogo_cache

            bib = self.biblioteca_calibre or config.BIBLIOTECA_CALIBRE_PADRAO
            if bib is None:
                return None 
            snapshot = resolver_caminho_catalogo_cache(
                biblioteca_path=bib.caminho,
                nome_biblioteca=bib.nome,
                cache_dir=config.PASTA_CACHE_CALIBRE_PADRAO,
            )
            return obter_catalogo_calibre(
                snapshot_path=snapshot,
                biblioteca_path=bib.caminho,
                biblioteca_url_nome=bib.url_nome,
            )
        except Exception as exc:
            logger.warning("Catálogo Calibre ignorado por erro: %s", exc)
            return None

    def _resolver_enriquecimentos_obras(
        self,
        obras: List[ObraCitada],
        pessoas: List[PessoaMencionada] | None = None,
        dados_video: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        if not obras:
            return None
        try:
            from calibre_enriquecimento import enriquecer_livros_citados

            catalogo = self._obter_catalogo_calibre()
            if catalogo is None:
                return None
            resultados = enriquecer_livros_citados(
                catalogo=catalogo,
                obras_citadas=obras,
                pessoas_mencionadas=pessoas,
            )
            mapa: Dict[str, Any] = {}
            for item in resultados:
                chave = (getattr(item, "titulo_citado", "") or "").strip().casefold()
                if chave and chave not in mapa:
                    mapa[chave] = item
            return mapa or None
        except Exception as exc:
            logger.warning("Enriquecimento Calibre ignorado por erro: %s", exc)
            return None

    def enriquecer_pessoas_existentes_calibre(self) -> Dict[str, int]:
        """Percorre todas as notas em `Pessoas/` e adiciona/atualiza `### 📚 No Calibre`."""
        stats = {"verificadas": 0, "com_correspondencia": 0, "atualizadas": 0}
        if not self.pasta_pessoas.exists():
            return stats

        catalogo = self._obter_catalogo_calibre()
        if catalogo is None:
            return stats

        for caminho in sorted(self.pasta_pessoas.glob("*.md")):
            stats["verificadas"] += 1
            conteudo = caminho.read_text(encoding="utf-8")
            m_titulo = re.search(r"(?m)^#\s+(.+?)\s*$", conteudo)
            nome = m_titulo.group(1).strip() if m_titulo else caminho.stem
            res_autor = catalogo.consultar_autor(nome)
            livros = getattr(res_autor, "livros", None) or []
            if not livros:
                continue
            stats["com_correspondencia"] += 1
            bloco = self.entidades._formatar_bloco_calibre_autor(livros)
            if not bloco:
                continue
            novo_conteudo = self.entidades._atualizar_seccao_bloco(
                conteudo, "### 📚 No Calibre", bloco
            )
            if novo_conteudo != conteudo:
                self._escrever_atomico(caminho, novo_conteudo)
                stats["atualizadas"] += 1

        return stats
            

    def _persistir_entidades_relacionadas(
        self,
        nota_wikilink: str,
        pessoas_validas: List[PessoaMencionada],
        obras: List[ObraCitada],
        temas: List[str],
        organizacoes_todas: List[str],
        artefactos: List[ArtefactoIA],
        videos_citados: Optional[List[VideoCitado]] = None,
        enriquecimentos_obras: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Cria/atualiza todas as notas atómicas ligadas a um vídeo ou palestra."""
        catalogo_calibre = self._obter_catalogo_calibre() if pessoas_validas else None
        for p in pessoas_validas:
            obras_desta_pessoa = [o.titulo for o in obras if p.nome in o.autores]
            livros_calibre = []
            if catalogo_calibre is not None:
                res_autor = catalogo_calibre.consultar_autor(p.nome)
                livros_calibre = getattr(res_autor, "livros", None) or []
            self.salvar_ou_atualizar_pessoa(
                p,
                nota_wikilink,
                obras_desta_pessoa,
                livros_calibre=livros_calibre,
            )

        mapa_obras = enriquecimentos_obras or {}
        
        
        for o in obras:
            chave = (o.titulo or "").strip().casefold()
            self.salvar_ou_atualizar_obra(
                o,
                nota_wikilink,
                enriquecimento=mapa_obras.get(chave),
                catalogo_zotero=self.catalogo_zotero,
            )

        for t in temas:
            self.salvar_ou_atualizar_tema(t, nota_wikilink)

        for org in organizacoes_todas:
            artefactos_da_org = [
                a.nome
                for a in artefactos
                if a.fabricante_ou_autor and a.fabricante_ou_autor.strip().lower() == org.lower()
            ]
            self.salvar_ou_atualizar_organizacao(org, nota_wikilink, artefactos_da_org)

        for a in artefactos:
            self.salvar_ou_atualizar_artefacto(a, nota_wikilink)

        if videos_citados:
            for v in videos_citados:
                canal_raw = (v.canal_ou_orador or "").strip()
                if canal_raw and eh_nome_valido_pessoa(canal_raw):
                    self.salvar_ou_atualizar_pessoa(
                        PessoaMencionada(
                            nome=canal_raw,
                            papel_ou_bio=f"Referenciado no vídeo citado '{v.titulo_ou_assunto}'.",
                        ),
                        nota_wikilink,
                        [],
                    )

    # ------------------------------------------------------------------
    # Nota diária
    # ------------------------------------------------------------------

    def formatar_entrada_diario(self, dados_video: Dict[str, Any], video_wikilink: str, data_leitura: str) -> str:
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

    def _encontrar_padrao_bloco_moc(
        self,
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
            padrao_bloco = self._encontrar_padrao_bloco_moc(conteudo, video_wikilink, video_id)
            if padrao_bloco is not None:
                novo_conteudo = padrao_bloco.sub(lambda _m: bloco_novo, conteudo, count=1)
                self._escrever_atomico(caminho_alvo, novo_conteudo)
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

            self._escrever_atomico(caminho_alvo, novo_conteudo)
            logger.info(f"    ✓ {caminho_alvo.name} atualizado com o novo bloco de metadados.\n")
        else:
            corpo = f"## 🗂️ Resumos dos Vídeos\n\n{bloco_novo}\n"
            self._escrever_atomico(caminho_alvo, corpo)
            logger.info(f"    ✓ {caminho_alvo.name} criado com o bloco de metadados.\n")

    def atualizar_nota_diaria(
        self,
        dados_video: Dict[str, Any],
        video_wikilink: str,
        analise: AnaliseVideo,
        data_leitura: Optional[str] = None,
        caminho_destino: Optional[Path] = None,
        marcador_id: Optional[str] = None,
    ):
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

        caminho_diario = self.vault_path / f"{data_leitura}.md"
        bloco_novo = self.formatar_entrada_diario(dados_video, video_wikilink, data_leitura).strip()

        if caminho_diario.exists():
            conteudo = caminho_diario.read_text(encoding="utf-8")

            if video_wikilink in conteudo:
                logger.info(
                    f"    ⏭️ Diário {data_leitura}.md já contém {video_wikilink}; a manter entrada existente.\n"
                )
                return

            novo_conteudo = self._inserir_antes_resenha(conteudo, bloco_novo)
            if novo_conteudo is not None:
                self._escrever_atomico(caminho_diario, novo_conteudo)
                logger.info(
                    f"    ✓ Diário {data_leitura}.md atualizado com o bloco de metadados antes da resenha.\n"
                )
                return

            novo_conteudo = conteudo.rstrip() + f"\n\n{bloco_novo}\n"
            self._escrever_atomico(caminho_diario, novo_conteudo)
            logger.info(f"    ✓ Diário {data_leitura}.md atualizado com o novo bloco de metadados.\n")
        else:
            self._escrever_atomico(caminho_diario, bloco_novo + "\n")
            logger.info(f"    ✓ Diário {data_leitura}.md criado com o bloco de metadados.\n")
    # ------------------------------------------------------------------
    # Delegação: Entidades
    # ------------------------------------------------------------------

    def _ligar_fabricante(self, fabricante: str, artefacto_nome: str, video_link: str):
        self.entidades.ligar_fabricante(fabricante, artefacto_nome, video_link)

    def salvar_ou_atualizar_pessoa(
        self,
        pessoa: PessoaMencionada,
        video_link: str,
        obras: List[str],
        livros_calibre: Optional[List[Any]] = None,
    ):
        self.entidades.salvar_ou_atualizar_pessoa(
            pessoa,
            video_link,
            obras,
            livros_calibre=livros_calibre,
        )

    def salvar_ou_atualizar_organizacao(
        self,
        nome: str,
        video_link: str,
        artefactos_relacionados: Optional[List[str]] = None,
    ):
        self.entidades.salvar_ou_atualizar_organizacao(nome, video_link, artefactos_relacionados)

    def salvar_ou_atualizar_obra(
        self,
        obra: ObraCitada,
        video_link: str,
        enriquecimento: Optional[Any] = None,
        catalogo_zotero: Optional[Any] = None,
    ):
        catalogo_efetivo = (
            catalogo_zotero if catalogo_zotero is not None else self.catalogo_zotero
        )
        self.entidades.salvar_ou_atualizar_obra(
            obra,
            video_link,
            enriquecimento=enriquecimento,
            catalogo_zotero=catalogo_efetivo,
        )
    def salvar_ou_atualizar_tema(self, tema: str, video_link: str):
        self.entidades.salvar_ou_atualizar_tema(tema, video_link)

    def salvar_ou_atualizar_artefacto(self, artefacto: ArtefactoIA, video_link: str):
        self.entidades.salvar_ou_atualizar_artefacto(artefacto, video_link)

    # ------------------------------------------------------------------
    # Delegação: Vídeos
    # ------------------------------------------------------------------

    def atualizar_indice_canal(self, nome_canal: Optional[str]) -> Optional[Path]:
        return self.canais.atualizar_canal(nome_canal)

    def atualizar_indices_canais(self) -> List[Path]:
        return self.canais.atualizar_todos_canais()
        
    def _resolver_video_citado(
        self,
        video: VideoCitado,
        historico: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, Optional[str]]:
        return self.videos.resolver_video_citado(video, historico)

    def _renderizar_seccao_videos_citados(
        self,
        videos_citados: List[VideoCitado],
        historico: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, List[str]]:
        return self.videos.renderizar_seccao_videos_citados(videos_citados, historico)

    def salvar_video(
        self,
        dados_video: Dict[str, Any],
        analise: AnaliseVideo,
        data_leitura: Optional[str] = None,
        enriquecimentos_obras: Optional[Dict[str, Any]] = None,
        pasta_destino: Optional[Path] = None,
        nome_nota: Optional[str] = None,
        prefixo_nota: Optional[str] = None,
        registar_diario: bool = True,
        caminho_destino_resumo: Optional[Path] = None,
        profundidade_citacoes: Optional[int] = None,
    ) -> Path:
        if enriquecimentos_obras is None:
            enriquecimentos_obras = self._resolver_enriquecimentos_obras(
                analise.obras,
                dados_video=dados_video,
            )

        return self.videos.salvar_video(
            dados_video,
            analise,
            data_leitura,
            enriquecimentos_obras=enriquecimentos_obras,
            pasta_destino=pasta_destino,
            nome_nota=nome_nota,
            prefixo_nota=prefixo_nota,
            registar_diario=registar_diario,
            caminho_destino_resumo=caminho_destino_resumo,
            profundidade_citacoes=profundidade_citacoes,
        )
        

    # ------------------------------------------------------------------
    # Delegação: Conferências
    # ------------------------------------------------------------------

    def obter_pasta_conferencia(self, nome_conferencia: str) -> Path:
        return self.conferencias.obter_pasta_conferencia(nome_conferencia)

    def salvar_palestra_conferencia(
        self,
        dados_video: Dict[str, Any],
        agenda: AgendaScout,
        sessao: SessaoScout,
        analise: PalestraAnalise,
        data_leitura: Optional[str] = None,
        historico: Optional[Dict[str, Any]] = None,
        enriquecimentos_obras: Optional[Dict[str, Any]] = None,
    ) -> Path:
        if enriquecimentos_obras is None:
            enriquecimentos_obras = self._resolver_enriquecimentos_obras(
                getattr(analise, "obras", []) or [],
                getattr(analise, "pessoas", []) or [],
            )
        return self.conferencias.salvar_palestra_conferencia(
            dados_video,
            agenda,
            sessao,
            analise,
            data_leitura,
            historico,
            enriquecimentos_obras=enriquecimentos_obras,
        )

    def salvar_ou_atualizar_moc_conferencia(
        self,
        dados_video: Dict[str, Any],
        agenda: AgendaScout,
        palestras_processadas: List[Dict[str, Any]],
        data_leitura: Optional[str] = None,
    ) -> Path:
        return self.conferencias.salvar_ou_atualizar_moc_conferencia(
            dados_video, agenda, palestras_processadas, data_leitura
        )

    def atualizar_diario_conferencia(
        self,
        dados_video: Dict[str, Any],
        agenda: AgendaScout,
        moc_wikilink: str,
        total_palestras: int,
        data_leitura: Optional[str] = None,
        pasta_conf_nome: Optional[str] = None,
    ):
        self.conferencias.atualizar_diario_conferencia(
            dados_video, agenda, moc_wikilink, total_palestras, data_leitura, pasta_conf_nome
        )