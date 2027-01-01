import sys
import re
import datetime
import argparse
import logging
from pathlib import Path
from typing import Optional

from cache_local import CacheLocalLLM
from lote_processamento import EstatisticasLote, executar_lote_videos
from sincronizacao_obras_estado import (
    descrever_ultima_sincronizacao as descrever_ultima_sincronizacao,
    resolver_caminho_estado_sincronizacao as resolver_caminho_estado_sincronizacao,
)
from vault.actualizar_fichas_obras import (
    DEFAULT_FALLBACK_DIAS,
    executar_sincronizacao_obras_padrao,
    formatar_resumo_sincronizacao_obras,
)
import config
from utils import configurar_logging
from extrator import YouTubeExtractor, extrair_id_youtube
from analyzer import VideoAnalyzer, _resolver_caminhos_canonicalizacao, QuotaExhaustedError
from vault_writer import ObsidianVaultWriter
from servicos import (
    NOME_HISTORICO as NOME_HISTORICO,
    atualizar_cadeias_citacoes as atualizar_cadeias_citacoes,
    carregar_historico as carregar_historico,
    criar_cache_local as _criar_cache_local,
    formatar_relatorio_estados_pipeline as formatar_relatorio_estados_pipeline,
    gravar_historico as gravar_historico,
    listar_estados_pipeline as listar_estados_pipeline,
    processar_colecao as processar_colecao,
    processar_fio_mesmo_canal as processar_fio_mesmo_canal,
    processar_um_video as processar_um_video,
    resolver_biblioteca_calibre as _resolver_biblioteca_calibre,
    resolver_biblioteca_zotero as _resolver_biblioteca_zotero,
    resolver_caminho_historico as _resolver_caminho_historico,
    resolver_catalogo_zotero as _resolver_catalogo_zotero,
    url_tem_playlist as _url_tem_playlist,
)

# Garante suporte a UTF-8 no terminal Windows para emojis e acentos
for _stream in (sys.stdout, sys.stderr):
    _reconfigure = getattr(_stream, "reconfigure", None)
    if callable(_reconfigure):
        try:
            _reconfigure(encoding="utf-8")
        except Exception:
            pass

logger = logging.getLogger("yt_obsidian")

def _validar_cofre(caminho: str | Path) -> bool:
    p = Path(caminho)
    return p.exists() and p.is_dir()


def _resolver_cofre(valor_indicado: Optional[str]) -> Path:
    candidatos: list[Path] = []
    if valor_indicado:
        candidatos.append(Path(valor_indicado))
    candidatos.append(Path(config.DEFAULT_VAULT_PATH))

    for c in candidatos:
        if _validar_cofre(c):
            if valor_indicado and c != Path(valor_indicado):
                print(
                    f"⚠️ Cofre indicado inválido ({valor_indicado!r}); "
                    f"a usar o valor por omissão: {c}",
                    file=sys.stderr,
                )
            return c

    raise SystemExit(
        f"ERRO: nenhum cofre válido. Indicado: {valor_indicado!r}; "
        f"por omissão: {config.DEFAULT_VAULT_PATH!r}."
    )

def _imprimir_quota_esgotada(exc: Exception, stats=None) -> None:
    contexto = getattr(exc, "contexto", "video")
    print("\n" + "=" * 60)
    print("⚠️  Quota da API Gemini esgotada (429 RESOURCE_EXHAUSTED).")
    if contexto == "segmento":
        indice = getattr(exc, "indice", None)
        total = getattr(exc, "total", None)
        if indice is not None and total is not None:
            print(f"    Ocorreu ao processar a secção {indice}/{total} do vídeo.")
        else:
            print("    Ocorreu ao processar uma secção do vídeo.")
        print("    Não é possível continuar a processar este vídeo.")
    else:
        print("    Não é possível processar mais vídeos nesta sessão.")
    if stats is not None:
        print(f"    Processados com sucesso: {stats.novos_integrados}/{stats.total_validos}")
        print(f"    Já existentes (saltados): {stats.ja_existentes}")
    print("    A quota é reposta diariamente. Os vídeos já processados estão no histórico")
    print("    e serão saltados na próxima execução.")
    print("    Verifique o plano/billing em https://aistudio.google.com/")
    print("=" * 60)
    

def processar_ficheiro_lista(
    caminho_lista: str,
    extrator: YouTubeExtractor,
    analyzer: VideoAnalyzer,
    writer: ObsidianVaultWriter,
    forcar: bool = False,
    modo_conferencia: Optional[str] = None,
    vault_path: Optional[str | Path] = None,
) -> None:
    caminho = Path(caminho_lista)
    if not caminho.exists():
        print(f"❌ Erro: O ficheiro de lista '{caminho_lista}' não foi encontrado.")
        return

    padrao_data = re.compile(r"^#\s*(\d{4}-\d{2}-\d{2})\s*$")
    data_leitura_atual = datetime.date.today().isoformat()
    entradas = []
    erros_formato = 0

    try:
        linhas = caminho.read_text(encoding="utf-8").splitlines()
    except Exception as e:
        print(f"❌ Erro ao ler o ficheiro '{caminho_lista}': {e}")
        return

    for num_linha, linha in enumerate(linhas, 1):
        linha = linha.strip()
        if not linha:
            continue

        match_data = padrao_data.match(linha)
        if match_data:
            data_str = match_data.group(1)
            try:
                datetime.date.fromisoformat(data_str)
                data_leitura_atual = data_str
                print(f"📅 Contexto de data alterado para: {data_leitura_atual}")
            except ValueError:
                print(f"⚠️ Aviso (linha {num_linha}): Data inválida encontrada '{data_str}'. A manter a anterior.")
            continue

        if linha.startswith("#"):
            continue

        if extrator.validar_url_youtube(linha) or "youtube.com" in linha or "youtu.be" in linha:
            if extrator.validar_url_youtube(linha):
                entradas.append((linha, data_leitura_atual))
            else:
                erros_formato += 1
                print(f"⚠️ Aviso (linha {num_linha}): URL do YouTube aparentemente inválido ou incompleto -> '{linha}'")
        else:
            erros_formato += 1
            print(f"⚠️ Aviso (linha {num_linha}): Linha ignorada por não ser um URL nem um cabeçalho válido -> '{linha}'")

    total = len(entradas)
    print(f"\n📋 Foram validados com sucesso {total} vídeos para processar em lote. (Erros/Avisos ignorados: {erros_formato})\n")

    if total == 0:
        print("ℹ️ Nenhum URL válido encontrado para processar.")
        return

    datas_por_url = {url: dt for url, dt in entradas}
    stats = EstatisticasLote(total_validos=total)

    try:
        executar_lote_videos(
            urls_validos=[url for url, _ in entradas],
            forcar=forcar,
            vault_path=vault_path,
            stats=stats,
            processar_fn=lambda url_item, forcar_item: processar_um_video(
                url_item,
                extrator,
                analyzer,
                writer,
                forcar=forcar_item,
                data_leitura=datas_por_url[url_item],
                modo_conferencia=modo_conferencia,
                vault_path=vault_path,
            ),
            extrair_id_fn=extrair_id_youtube,
            resolver_hist_fn=_resolver_caminho_historico,
            carregar_hist_fn=carregar_historico,
            estado_pipeline=getattr(analyzer, "estado_pipeline", None),
            on_inicio_item=lambda idx, tot, _url: print(f"\n[{idx}/{tot}]"),
        )
    except QuotaExhaustedError as q:
        _imprimir_quota_esgotada(q, stats=stats)
        raise SystemExit(1)
    
    termo_video = "vídeo integrado" if stats.novos_integrados == 1 else "vídeos integrados"
    termo_ignorado = "ignorado" if stats.ja_existentes == 1 else "ignorados"
    termo_falha = "com falha" if stats.falhas == 1 else "com falhas"
    
    print("\n=======================================================")
    print(
        f"🏁 Processamento Concluído: {stats.novos_integrados}/{total} {termo_video} com sucesso "
        f"({stats.ja_existentes} {termo_ignorado}, {stats.falhas} {termo_falha})!"
    )
    print("=======================================================\n")


def mostrar_revisao_canonicalizacao(vault_path: Optional[str | Path] = None) -> None:
    """Opção 5: mostra o conteúdo de revisao.md (pares ambíguos para confirmação manual)."""
    _, _, revisao_path = _resolver_caminhos_canonicalizacao(vault_path)
    caminho = Path(revisao_path)
    if not caminho.exists():
        print("\n✓ Não há pares para revisão (o ficheiro revisao.md não existe ou está vazio).")
        return
    conteudo = caminho.read_text(encoding="utf-8").strip()
    if not conteudo:
        print("\n✓ O ficheiro revisao.md está vazio — nada para rever.")
        return
    print(f"\n📋 {caminho.resolve()}\n")
    print(conteudo)


def mostrar_config_canonicalizacao(vault_path: Optional[str | Path] = None) -> None:
    """Opção 6: mostra os paths e thresholds usados pela canonicalização."""
    aliases, decisoes, revisao = _resolver_caminhos_canonicalizacao(vault_path)
    thr_auto = getattr(config, "CANON_THRESHOLD_FUSAO_AUTO", 95)
    thr_rev = getattr(config, "CANON_THRESHOLD_REVISAO", 85)
    blocking = getattr(config, "CANON_BLOCKING_POR_ULTIMO_TOKEN", True)
    aprender = getattr(config, "CANON_APRENDER_ALIASES", True)

    print("\n📁 Canonicalização — configuração em uso:")
    print(f"   aliases:              {Path(aliases).resolve()}")
    print(f"   decisões (auditoria): {Path(decisoes).resolve()}")
    print(f"   revisão:              {Path(revisao).resolve()}")
    print(f"   threshold fusão:      {thr_auto}   (>= funde automaticamente)")
    print(f"   threshold revisão:    {thr_rev}   (entre este e o de fusão vai para revisao.md)")
    print(f"   blocking:             {'último token' if blocking else 'todos os canónicos'}")
    print(f"   aprender aliases:     {'sim' if aprender else 'não'}")

    print("\n📄 Estado dos ficheiros:")
    for rotulo, caminho in (("aliases", aliases), ("decisões", decisoes), ("revisão", revisao)):
        p = Path(caminho)
        estado = f"existe ({p.stat().st_size} bytes)" if p.exists() else "não existe"
        print(f"   {rotulo}: {estado}")


def mostrar_estatisticas_cache(cache: CacheLocalLLM) -> None:
    qtd, total_bytes = cache.estatisticas()
    estado = "desativado" if not cache.ativo else ("apenas leitura" if cache.apenas_leitura else "ativo")
    kb = total_bytes / 1024
    print(f"\n💾 Cache local ({estado}):")
    print(f"   pasta:    {cache.cache_dir.resolve()}")
    print(f"   entradas: {qtd}")
    print(f"   tamanho:  {kb:.1f} KB ({total_bytes} bytes)")


def limpar_cache_local(cache: CacheLocalLLM, confirmar: bool = True) -> None:
    qtd, _ = cache.estatisticas()
    if qtd == 0:
        print("\n✓ a cache local já está vazia.")
        return
    if confirmar:
        resp = input(f"\nRemover {qtd} entrada(s) da cache em '{cache.cache_dir}'? [s/N]: ").strip().lower()
        if resp not in ("s", "sim"):
            print("Operação cancelada.")
            return
    removidos = cache.limpar()
    print(f"✓ Cache limpo ({removidos} ficheiro(s) removido(s)).")


def menu_interativo(
    vault_path: str,
    sem_cache: bool = False,
    so_cache: bool = False,
    biblioteca_calibre: Optional[config.BibliotecaCalibreConfig] = None,
    validar_links: bool = True,
    biblioteca_zotero: Optional[config.BibliotecaZoteroConfig] = None,
) -> None:
    """Delega o menu interativo para `menu_cli`, preservando compatibilidade de `main`."""
    from menu_cli import executar_menu_interativo

    executar_menu_interativo(
        sys.modules[__name__],
        vault_path=vault_path,
        sem_cache=sem_cache,
        so_cache=so_cache,
        biblioteca_calibre=biblioteca_calibre,
        validar_links=validar_links,
        biblioteca_zotero=biblioteca_zotero,
    )




def main() -> None:
    global logger
    parser = argparse.ArgumentParser(description="Extrai conhecimento de vídeos do YouTube diretamente para o Obsidian.")
    parser.add_argument("url", nargs="?", help="URL do vídeo do YouTube a processar")
    parser.add_argument("--lista", "-l", help="Caminho para ficheiro .txt com lista de URLs")
 
    parser.add_argument(
        "--vault", "-v",
        default=None,
        help="Caminho para a pasta do Vault do Obsidian (por omissão: OBSIDIAN_VAULT_PATH ou 'Obsidian Vault')",
    )
    
    parser.add_argument(
        "--calibre",
        "-c",
        default=None,
        help="Nome (de BIBLIOTECAS_CALIBRE_CONHECIDAS) ou caminho da biblioteca Calibre",
    )
    parser.add_argument(
        "--zotero",
        "-z",
        default=None,
        help="Nome (de BIBLIOTECAS_ZOTERO_CONHECIDAS), caminho da pasta/zotero.sqlite do Zotero, ou 'desativado'",
    )
    parser.add_argument(
        "--atualizar-pessoas-calibre",
        action="store_true",
        help="Percorre todas as notas em Pessoas/ e adiciona/atualiza a secção ### 📚 No Calibre",
    )
    parser.add_argument(
        "--sincronizar-obras",
        action="store_true",
        help="Reconcilia fichas de obras com Calibre/Zotero e cria fichas para novidades recentes",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simula a sincronização de obras sem gravar alterações nem atualizar o estado",
    )
    parser.add_argument(
        "--sem-novas",
        action="store_true",
        help="Na sincronização de obras, reconcilia apenas fichas existentes sem criar novas",
    )
    parser.add_argument(
        "--fallback-dias",
        type=int,
        default=DEFAULT_FALLBACK_DIAS,
        help="Dias de recuo para novidades na primeira sincronização (por omissão: 7)",
    )
    parser.add_argument(
        "--estado",
        default=None,
        help="Caminho do ficheiro JSON de estado da sincronização de obras",
    )
    
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Mostra detalhes completos no resumo da sincronização de obras",
    )
    parser.add_argument("--forcar", "-f", action="store_true", help="Forçar reprocessamento mesmo se já estiver no histórico")
    parser.add_argument("--split", action="store_true", help="Forçar modo conferência (dividir em notas por palestra)")
    parser.add_argument("--unico", action="store_true", help="Forçar nota única consolidada mesmo se for vídeo longo")
    parser.add_argument("--sem-cache", action="store_true", help="Desativa a cache local de respostas LLM")
    parser.add_argument("--so-cache", action="store_true", help="Lê apenas da cache local sem gravar novas entradas")
    parser.add_argument("--limpar-cache", action="store_true", help="Limpa a cache local do cofre antes de executar")
    parser.add_argument(
        "--validar-links",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Validar links externos ativos antes de gravar a nota (por omissão: sim)",
    )
    parser.add_argument(
        "--no-playlist",
        action="store_true",
        help="Processa apenas o vídeo indicado mesmo que o URL contenha uma playlist",
    )
    
    parser.add_argument(
        "--tipo-colecao",
        choices=["playlist", "disciplina", "serie"],
        default="playlist",
        help="Tipo da coleção no MOC (por omissão: playlist)",
    )
    parser.add_argument(
        "--nome-colecao",
        default=None,
        help="Substitui o título da coleção no MOC",
    )
    parser.add_argument(
        "--codigo-pasta",
        default=None,
        help="Código/identificador de pasta da coleção",
    )
    parser.add_argument(
        "--prefixo-item",
        default=None,
        help="Prefixo aplicado aos itens da coleção",
    )
    parser.add_argument(
        "--bonus-ultimos",
        type=int,
        default=0,
        help="Marca os últimos N itens da coleção como bónus (por omissão: 0)",
    )
    parser.add_argument(
        "--rotulo-bonus",
        default="Bónus",
        help="Rótulo usado nos itens marcados como bónus (por omissão: Bónus)",
    )
    parser.add_argument(
        "--tags-extra",
        nargs="+",
        default=None,
        help="Tags extra a associar à coleção (ex.: --tags-extra python pkm)",
    )
    parser.add_argument(
        "--processar-videos",
        action="store_true",
        help="Processa também os vídeos individuais da coleção após gerar/atualizar o MOC",
    )
    parser.add_argument(
        "--saltar-bonus",
        action="store_true",
        help="Salta os itens marcados como bónus ao processar os vídeos da coleção",
    )
    parser.add_argument(
        "--max-videos",
        type=int,
        default=None,
        help="Limita o número de vídeos a processar nesta sessão (retoma nas seguintes)",
    )
    parser.add_argument(
        "--profundidade-citacoes",
        type=int,
        default=None,
        help=(
            "Profundidade máxima da secção reticular 'Cadeia de Vídeos Citados' "
            f"(por omissão: {config.PROFUNDIDADE_CITACOES_PADRAO})"
        ),
    )
    parser.add_argument(
        "--atualizar-cadeia-citacoes",
        action="store_true",
        help="Atualiza a secção 'Cadeia de Vídeos Citados' em todas as notas existentes do cofre",
    )
    parser.add_argument(
        "--seguir-fio",
        action="store_true",
        help=(
            "Segue e processa automaticamente vídeos citados do mesmo canal até "
            "--profundidade-citacoes (retomável; respeita --max-videos)"
        ),
    )
    parser.add_argument(
        "--pausa-fio",
        type=float,
        default=None,
        help=(
            "Pausa em segundos entre vídeos novos no seguimento de fio "
            f"(por omissão: {int(config.PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS)}s)"
        ),
    )
    parser.add_argument(
        "--estado-pipeline",
        action="store_true",
        help="Mostra o resumo do estado persistido do pipeline por vídeo (passos, degradados e erros)",
    )
    parser.add_argument(
        "--apenas-problemas",
        action="store_true",
        help="Com --estado-pipeline, lista apenas vídeos incompletos, degradados ou com erro",
    )
    
    args = parser.parse_args()

    vault_path = _resolver_cofre(args.vault)
    try:
        logger = configurar_logging(str(vault_path))
    except Exception as exc:
        print(f"⚠️ Logging não configurado em {vault_path}: {exc}", file=sys.stderr)

    if args.estado_pipeline:
        estados = listar_estados_pipeline(
            vault_path=vault_path,
            apenas_problemas=args.apenas_problemas,
        )
        print(
            formatar_relatorio_estados_pipeline(
                estados,
                apenas_problemas=args.apenas_problemas,
            )
        )
        return

    bib_calibre = _resolver_biblioteca_calibre(args.calibre)
    cache = _criar_cache_local(str(vault_path), sem_cache=args.sem_cache, so_cache=args.so_cache)
    extrator = YouTubeExtractor()
    analyzer = VideoAnalyzer(vault_path=str(vault_path), cache=cache)
    if args.zotero is not None:
        bib_zotero = _resolver_biblioteca_zotero(args.zotero)
        catalogo_zotero = (
            _resolver_catalogo_zotero(bib_zotero.caminho) if bib_zotero is not None else None
        )
    else:
        bib_zotero = _resolver_biblioteca_zotero()
        catalogo_zotero = _resolver_catalogo_zotero()
    writer = ObsidianVaultWriter(
        str(vault_path),
        biblioteca_calibre=bib_calibre,
        catalogo_zotero=catalogo_zotero,
        validar_links=args.validar_links, 
    )

    modo_conf = "split" if args.split else ("unico" if args.unico else None)

    if args.limpar_cache:
        limpar_cache_local(cache, confirmar=False)
        if (
            not args.url
            and not args.lista
            and not args.atualizar_pessoas_calibre
            and not args.sincronizar_obras
        ):
            return

    if args.atualizar_cadeia_citacoes:
        stats_cad = atualizar_cadeias_citacoes(
            vault_path=vault_path,
            max_depth=args.profundidade_citacoes,
            writer=writer,
        )
        print(
            f"✓ Notas analisadas: {stats_cad['analisadas']} | "
            f"Com cadeia (nível ≥ 2): {stats_cad['com_cadeia']} | "
            f"Atualizadas: {stats_cad['atualizadas']}"
        )
        return

    if args.atualizar_pessoas_calibre:
        stats = writer.enriquecer_pessoas_existentes_calibre()
        print(
            f"✓ Pessoas verificadas: {stats['verificadas']} | "
            f"Com livros no Calibre: {stats['com_correspondencia']} | "
            f"Notas atualizadas: {stats['atualizadas']}"
        )
        if not args.url and not args.lista and not args.sincronizar_obras:
            return

    if args.sincronizar_obras:
        resultado, estado_efetivo = executar_sincronizacao_obras_padrao(
            writer,
            criar_novas_recentes=not args.sem_novas,
            fallback_dias=args.fallback_dias,
            dry_run=args.dry_run,
            caminho_estado=args.estado,
        )
        incluir_ficheiros = bool(
            args.verbose
            or resultado.reconciliacao.fichas_alteradas
            or resultado.fichas_criadas
        )
        print(
            formatar_resumo_sincronizacao_obras(
                resultado,
                estado_efetivo,
                incluir_ficheiros=incluir_ficheiros,
            )
        )
        if not args.url and not args.lista:
            return

    if args.url:
        if _url_tem_playlist(args.url) and not args.no_playlist:
            try:
                processar_colecao(
                    args.url,
                    extrator,
                    analyzer,
                    writer,
                    tipo_colecao=args.tipo_colecao,
                    nome_colecao=args.nome_colecao,
                    codigo_pasta=args.codigo_pasta,
                    prefixo_item=args.prefixo_item,
                    bonus_ultimos=args.bonus_ultimos,
                    rotulo_bonus=args.rotulo_bonus,
                    tags_extra=args.tags_extra,
                    processar_videos=args.processar_videos,
                    saltar_bonus=args.saltar_bonus,
                    max_videos=args.max_videos,
                    forcar=args.forcar,
                    modo_conferencia=modo_conf,
                    vault_path=str(vault_path),
                    profundidade_citacoes=args.profundidade_citacoes,
                )
                return
            except QuotaExhaustedError as q:
                _imprimir_quota_esgotada(q)
                raise SystemExit(1)
            except Exception as exc:
                print(f"❌ Erro ao processar a coleção {args.url}: {exc}")
                logger.exception("Falha ao processar a coleção %s", args.url)
                return

        try:
            if args.seguir_fio:
                estado_fio = processar_fio_mesmo_canal(
                    args.url,
                    extrator,
                    analyzer,
                    writer,
                    max_depth=args.profundidade_citacoes,
                    max_videos=args.max_videos,
                    forcar=args.forcar,
                    modo_conferencia=modo_conf,
                    vault_path=str(vault_path),
                    pausa_entre_videos=args.pausa_fio,
                )
                if estado_fio is not None:
                    print(
                        f"✓ Fio concluído: {estado_fio.completed} | "
                        f"Visitados: {len(estado_fio.visited)} | "
                        f"Pendentes: {len(estado_fio.pending)}"
                    )
                else:
                    print("ℹ️ Fio interrompido antes de gravar estado inicial.")
            else:
                processar_um_video(
                    args.url, extrator, analyzer, writer,
                    forcar=args.forcar,
                    modo_conferencia=modo_conf,
                    vault_path=str(vault_path),
                    profundidade_citacoes=args.profundidade_citacoes,
                )
        except QuotaExhaustedError as q:
            _imprimir_quota_esgotada(q)
            raise SystemExit(1)
    elif args.lista:
        processar_ficheiro_lista(
            args.lista, extrator, analyzer, writer,
            forcar=args.forcar,
            vault_path=str(vault_path),     # ← era args.vault
            modo_conferencia=modo_conf,
        )
    else:
        try: 
            menu_interativo(
                str(vault_path),                # ← era args.vault
                sem_cache=args.sem_cache,
                so_cache=args.so_cache,
                biblioteca_calibre=bib_calibre,
                biblioteca_zotero=bib_zotero,
            )
        except QuotaExhaustedError as q:
            _imprimir_quota_esgotada(q)
            raise SystemExit(1)
        

if __name__ == "__main__":
    main()