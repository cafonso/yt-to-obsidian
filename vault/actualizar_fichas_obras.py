from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any
import unicodedata

from calibre_enriquecimento import enriquecer_livros_citados
from sincronizacao_obras_estado import (
    ler_ultima_sincronizacao,
    parse_data_utc,
    registar_ultima_sincronizacao,
    resolver_caminho_estado_sincronizacao,
)
from vault.core import limpar_nome_ficheiro
from vault.entidades import (
    EntidadesWriter,
    ObraCitada,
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
    dry_run: bool = True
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

def _chave_texto_normalizada(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto or "")
    sem_acentos = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    limpo = re.sub(r"[^a-z0-9]+", " ", sem_acentos.lower())
    return " ".join(limpo.split())


def _normalizar_doi(doi: str) -> str:
    limpo = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", (doi or "").strip(), flags=re.IGNORECASE)
    return limpo.strip().rstrip(".,;").lower()


def _extrair_dois_nota(conteudo: str) -> set[str]:
    dois: set[str] = set()
    for match in re.finditer(r"10\.\d{4,9}/[^\s\"'<>\]\)]+", conteudo or ""):
        norm = _normalizar_doi(match.group(0))
        if norm:
            dois.add(norm)
    return dois


def _variantes_titulo_para_chave(titulo: str) -> list[str]:
    limpo = (titulo or "").strip()
    if not limpo:
        return []

    variantes: list[str] = [limpo]
    sem_sigla = re.sub(
        r"\s*[\(\[][A-Za-z][A-Za-z0-9\-]{1,20}[\)\]]\s*$",
        "",
        limpo,
    ).strip()
    if sem_sigla and sem_sigla not in variantes:
        variantes.append(sem_sigla)

    for base in list(variantes):
        if ":" in base:
            prefixo = base.split(":", 1)[0].strip()
            if len(prefixo) >= 12 or len(prefixo.split()) >= 2:
                if prefixo not in variantes:
                    variantes.append(prefixo)

    return variantes


def _registar_chaves_titulo(titulo: str, chaves: set[str]) -> None:
    for variante in _variantes_titulo_para_chave(titulo):
        chave_arq = limpar_nome_ficheiro(variante).strip().lower()
        if chave_arq:
            chaves.add(chave_arq)
        chave_norm = _chave_texto_normalizada(variante)
        if chave_norm:
            chaves.add(chave_norm)


def _construir_indice_fichas_existentes(pasta_livros: Path) -> set[str]:
    chaves: set[str] = set()
    if not pasta_livros.is_dir():
        return chaves
    for caminho in pasta_livros.glob("*.md"):
        _registar_chaves_titulo(caminho.stem, chaves)
    return chaves


def _ja_existe_ficha_para_obra(
    titulo: str,
    chaves_existentes: set[str],
    *,
    doi: str = "",
    dois_existentes: set[str] | None = None,
) -> bool:
    if doi and dois_existentes is not None:
        if _normalizar_doi(doi) in dois_existentes:
            return True

    for variante in _variantes_titulo_para_chave(titulo):
        chave_ficheiro = limpar_nome_ficheiro(variante).strip().lower()
        if chave_ficheiro and chave_ficheiro in chaves_existentes:
            return True
        chave_norm = _chave_texto_normalizada(variante)
        if chave_norm and chave_norm in chaves_existentes:
            return True
    return False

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
    
@dataclass
class ResultadoSincronizacaoObras:
    reconciliacao: ResultadoReconciliacaoObras
    novas_criadas: int = 0
    novas_calibre: int = 0
    novas_zotero: int = 0
    ignoradas_existentes: int = 0
    ignoradas_sem_data_ou_antigas: int = 0
    corte_utc: str | None = None
    dry_run: bool = True
    fichas_criadas: list[str] = field(default_factory=list)


def _resolver_corte_novidades(
    caminho_estado: str | Path | None,
    fallback_dias: int,
    agora_utc: datetime,
) -> datetime | None:
    """Devolve o instante de corte UTC para novidades recentes, ou None se não houver base."""
    ultimo = ler_ultima_sincronizacao(caminho_estado)
    if ultimo is not None:
        return ultimo
    if fallback_dias > 0:
        return agora_utc - timedelta(days=fallback_dias)
    return None


def _fichas_existentes_normalizadas(pasta_livros: Path) -> set[str]:
    """Recolhe nomes de ficheiro .md já existentes (em minúsculas) para evitar duplicados."""
    if not pasta_livros.is_dir():
        return set()
    return {p.stem.strip().lower() for p in pasta_livros.glob("*.md")}


def sincronizar_obras_catalogos(
    core: ObsidianVaultWriter,
    catalogo_calibre: CatalogoCalibre | None = None,
    catalogo_zotero: CatalogoZotero | None = None,
    criar_novas_recentes: bool = True,
    fallback_dias: int = 7,
    dry_run: bool = False,
    caminho_estado: str | Path | None = None,
    agora: datetime | None = None,
) -> ResultadoSincronizacaoObras:
    """
    1. Reconcilia fichas existentes de forma idempotente.
    2. Opcionalmente cria fichas novas apenas para itens adicionados recentemente
       no Calibre ou no Zotero (após a última sincronização bem-sucedida).
    3. Atualiza o timestamp da última sincronização apenas quando `not dry_run` e sem falhas.
    """
    instante_inicio = parse_data_utc(agora) or datetime.now(timezone.utc)
    reconciliacao = reconciliar_obras_existentes(
        core=core,
        catalogo_calibre=catalogo_calibre,
        catalogo_zotero=catalogo_zotero,
        dry_run=dry_run,
    )

    corte = (
        _resolver_corte_novidades(
            caminho_estado=caminho_estado,
            fallback_dias=fallback_dias,
            agora_utc=instante_inicio,
        )
        if criar_novas_recentes
        else None
    )

    resultado = ResultadoSincronizacaoObras(
        reconciliacao=reconciliacao,
        corte_utc=corte.isoformat() if corte is not None else None,
        dry_run=dry_run,
    )

    pasta_raw = getattr(core, "pasta_livros", None)
    pasta_livros = Path(pasta_raw) if pasta_raw else None
    pasta_valida = bool(pasta_livros and pasta_livros.is_dir())

    chaves_existentes: set[str] = set()
    dois_existentes: set[str] = set()
    if pasta_valida and pasta_livros is not None:
        for p in pasta_livros.glob("*.md"):
            stem = p.stem.strip()
            if stem:
                _registar_chaves_titulo(stem, chaves_existentes)
            try:
                conteudo = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            titulo_h1 = _extrair_titulo_nota(conteudo, fallback="")
            if titulo_h1:
                _registar_chaves_titulo(titulo_h1, chaves_existentes)
            dois_existentes.update(_extrair_dois_nota(conteudo))

    writer_entidades = EntidadesWriter(core) if pasta_valida else None
    candidatos: list[tuple[str, ObraCitada]] = []

    if criar_novas_recentes and corte is not None:
        if catalogo_calibre is not None:
            for lv in getattr(catalogo_calibre, "livros", []):
                dt_item = parse_data_utc(getattr(lv, "adicionado_em", None))
                if dt_item is None or dt_item <= corte:
                    resultado.ignoradas_sem_data_ou_antigas += 1
                    continue
                if not lv.titulo.strip():
                    continue
                obra = ObraCitada(
                    tipo="livro",
                    titulo=lv.titulo.strip(),
                    autores=list(lv.autores or []),
                    contexto="",
                )
                candidatos.append(("calibre", obra))

        if catalogo_zotero is not None:
            for item in getattr(catalogo_zotero, "entradas", []):
                dt_item = parse_data_utc(getattr(item, "data_adicao", None))
                if dt_item is None or dt_item <= corte:
                    resultado.ignoradas_sem_data_ou_antigas += 1
                    continue
                if not item.titulo.strip():
                    continue
                tipo_obra = "artigo" if item.item_type != "book" else "livro"
                obra = ObraCitada(
                    tipo=tipo_obra,
                    titulo=item.titulo.strip(),
                    autores=list(item.autores or []),
                    contexto="",
                    doi=(getattr(item, "doi", "") or None),
                )
                candidatos.append(("zotero", obra))

    for origem, obra in candidatos:
        doi_obra = getattr(obra, "doi", "") or ""
        if _ja_existe_ficha_para_obra(
            obra.titulo,
            chaves_existentes,
            doi=doi_obra,
            dois_existentes=dois_existentes,
        ):
            resultado.ignoradas_existentes += 1
            continue

        if not dry_run and not pasta_valida:
            continue

        _registar_chaves_titulo(obra.titulo, chaves_existentes)
        if doi_obra:
            dois_existentes.add(_normalizar_doi(doi_obra))

        nome_md = f"{limpar_nome_ficheiro(obra.titulo)}.md"
        resultado.novas_criadas += 1
        resultado.fichas_criadas.append(nome_md)
        if origem == "calibre":
            resultado.novas_calibre += 1
        else:
            resultado.novas_zotero += 1

        if not dry_run and writer_entidades is not None:
            writer_entidades.salvar_ou_atualizar_obra(
                obra=obra,
                video_link="",
                enriquecimento=None,
                catalogo_zotero=catalogo_zotero,
            )

    if not dry_run:
        registar_ultima_sincronizacao(
            caminho_estado=caminho_estado,
            instante_utc=instante_inicio,
        )

    return resultado


DEFAULT_CRIAR_NOVAS_RECENTES = True
DEFAULT_FALLBACK_DIAS = 7
DEFAULT_DRY_RUN = False


def executar_sincronizacao_obras_padrao(
    core: ObsidianVaultWriter,
    *,
    catalogo_calibre: CatalogoCalibre | None = None,
    catalogo_zotero: CatalogoZotero | None = None,
    criar_novas_recentes: bool = DEFAULT_CRIAR_NOVAS_RECENTES,
    fallback_dias: int = DEFAULT_FALLBACK_DIAS,
    dry_run: bool = DEFAULT_DRY_RUN,
    caminho_estado: str | Path | None = None,
    pasta_cache: str | Path | None = None,
    agora: datetime | None = None,
) -> tuple[ResultadoSincronizacaoObras, Path]:
    """Orquestrador único com defaults partilhados para CLI, menu TUI e Streamlit."""
    estado_path = resolver_caminho_estado_sincronizacao(
        caminho_estado=caminho_estado,
        pasta_cache=pasta_cache,
    )

    calibre_efetivo = catalogo_calibre
    if calibre_efetivo is None and hasattr(core, "_obter_catalogo_calibre"):
        calibre_efetivo = core._obter_catalogo_calibre()

    zotero_efetivo = catalogo_zotero
    if zotero_efetivo is None:
        zotero_efetivo = getattr(core, "catalogo_zotero", None)

    resultado = sincronizar_obras_catalogos(
        core=core,
        catalogo_calibre=calibre_efetivo,
        catalogo_zotero=zotero_efetivo,
        criar_novas_recentes=criar_novas_recentes,
        fallback_dias=fallback_dias,
        dry_run=dry_run,
        caminho_estado=estado_path,
        agora=agora,
    )
    return resultado, estado_path


def _formatar_lista_curta_ficheiros(
    rotulo: str,
    ficheiros: list[str],
    limite: int = 10,
) -> str:
    if not ficheiros:
        return ""
    mostrados = ficheiros[:limite]
    resto = len(ficheiros) - len(mostrados)
    sufixo = f" ... (+{resto})" if resto > 0 else ""
    return f"{rotulo} ({len(ficheiros)}): " + ", ".join(mostrados) + sufixo


def formatar_resumo_sincronizacao_obras(
    resultado: ResultadoSincronizacaoObras,
    caminho_estado: str | Path | None = None,
    *,
    incluir_ficheiros: bool = False,
    limite_ficheiros: int = 10,
) -> str:
    """Formata um resumo compacto de 2-3 linhas para terminal, menu e UI."""
    rec = resultado.reconciliacao
    if resultado.dry_run:
        estado_txt = "dry-run (nenhum ficheiro alterado ou criado)"
        rotulo_rec = "A alterar"
        rotulo_novas = "A criar"
        rotulo_alt = "Seriam alteradas"
        rotulo_cri = "Seriam criadas"
    else:
        estado_txt = "atualizado"
        rotulo_rec = "Reconciliadas"
        rotulo_novas = "Novas"
        rotulo_alt = "Alteradas"
        rotulo_cri = "Criadas"
    destino_txt = f" ({Path(caminho_estado).as_posix()})" if caminho_estado else ""

    linhas = [
        (
            f"{rotulo_rec}: {rec.atualizadas}/{rec.total_fichas} "
            f"(Calibre: {rec.matches_calibre}, Zotero: {rec.matches_zotero}) | "
            f"{rotulo_novas}: {resultado.novas_criadas} "
            f"(Calibre: {resultado.novas_calibre}, Zotero: {resultado.novas_zotero})"
        ),
        f"Estado: {estado_txt}{destino_txt}",
    ]

    if incluir_ficheiros:
        alt_txt = _formatar_lista_curta_ficheiros(
            rotulo_alt, rec.fichas_alteradas, limite=limite_ficheiros
        )
        cri_txt = _formatar_lista_curta_ficheiros(
            rotulo_cri, resultado.fichas_criadas, limite=limite_ficheiros
        )
        if alt_txt:
            linhas.append(alt_txt)
        if cri_txt:
            linhas.append(cri_txt)

    return "\n".join(linhas)

    
if __name__ == "__main__":
    import config
    from calibre_integracao import carregar_contexto_catalogo
    from vault.core import ObsidianVaultWriter
    from zotero_enriquecimento import obter_catalogo_zotero_seguro

    writer = ObsidianVaultWriter(vault_path=config.DEFAULT_VAULT_PATH)

    ctx_calibre = None
    if config.BIBLIOTECA_CALIBRE_PADRAO is not None:
        ctx_calibre = carregar_contexto_catalogo(
            biblioteca_caminho=config.BIBLIOTECA_CALIBRE_PADRAO.caminho,
            biblioteca_nome=config.BIBLIOTECA_CALIBRE_PADRAO.nome,
            biblioteca_url_nome=config.BIBLIOTECA_CALIBRE_PADRAO.url_nome,
        )
        if ctx_calibre.aviso:
            logger.warning(ctx_calibre.aviso)

    cat_calibre = ctx_calibre.catalogo if ctx_calibre else None
    cat_zotero = obter_catalogo_zotero_seguro(ativado=config.ZOTERO_ATIVADO)

    res = reconciliar_obras_existentes(
        core=writer,
        catalogo_calibre=cat_calibre,
        catalogo_zotero=cat_zotero,
        dry_run=True,
    )
    print(res)