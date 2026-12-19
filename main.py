import os
import sys
import re
import json
import datetime
import argparse
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from cache_local import CacheLocalLLM
from lote_processamento import EstatisticasLote, executar_lote_videos
from sincronizacao_obras_estado import (
    descrever_ultima_sincronizacao,
    resolver_caminho_estado_sincronizacao,
)
from vault.actualizar_fichas_obras import (
    DEFAULT_FALLBACK_DIAS,
    executar_sincronizacao_obras_padrao,
    formatar_resumo_sincronizacao_obras,
)

from vault.colecoes import ColecoesWriter, construir_colecao_moc
from vault.core import limpar_nome_ficheiro

from zotero_catalogo import CatalogoZotero


# Garante suporte a UTF-8 no terminal Windows para emojis e acentos
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

import config
from utils import configurar_logging
from regras import deve_saltar
from extrator import YouTubeExtractor, extrair_id_youtube
from analyzer import VideoAnalyzer, _resolver_caminhos_canonicalizacao, QuotaExhaustedError
from vault_writer import ObsidianVaultWriter
import logging

logger = logging.getLogger("yt_obsidian")


NOME_HISTORICO = "historico_processados.json"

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
                    f"a usar o default: {c}",
                    file=sys.stderr,
                )
            return c

    raise SystemExit(
        f"ERRO: nenhum cofre válido. Indicado: {valor_indicado!r}; "
        f"default: {config.DEFAULT_VAULT_PATH!r}."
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
    

def _resolver_caminho_historico(vault_path: Optional[str | Path] = None) -> Path:
    """Resolve o ficheiro de histórico para o cofre atual, com fallback para o diretório de trabalho."""
    if vault_path:
        base_dir = Path(vault_path)
        if base_dir.exists() and base_dir.is_dir():
            return base_dir / NOME_HISTORICO
    return Path(NOME_HISTORICO)


def _resolver_biblioteca_calibre(
    valor: Optional[str] = None,
) -> Optional[config.BibliotecaCalibreConfig]:
    """Resolve uma biblioteca Calibre por nome conhecido ou caminho de pasta.

    Devolve None se não houver biblioteca configurada nem valor indicado.
    """
    if not valor or not valor.strip():
        return config.BIBLIOTECA_CALIBRE_PADRAO  # pode ser None

    termo = valor.strip()
    termo_cf = termo.casefold()
    for bib in config.BIBLIOTECAS_CALIBRE_CONHECIDAS:
        if bib.nome.casefold() == termo_cf:
            return bib

    caminho = Path(termo)
    if not caminho.exists():
        logger.warning("Biblioteca Calibre indicada não existe: %s", caminho)
        return None
    nome = caminho.name or str(caminho)
    return config.BibliotecaCalibreConfig(nome=nome, caminho=caminho, url_nome=nome)


def carregar_historico(caminho_historico: Path) -> dict:
    if caminho_historico.exists():
        try:
            return json.loads(caminho_historico.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("Não foi possível ler o histórico '%s': %s", caminho_historico, e)
            return {}
    return {}


def gravar_historico(historico: dict, caminho_historico: Path) -> None:
    try:
        caminho_historico.parent.mkdir(parents=True, exist_ok=True)
        caminho_historico.write_text(
            json.dumps(historico, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as e:
        logger.warning("Não foi possível gravar o histórico '%s': %s", caminho_historico, e)


def _obter_vault_de_writer(writer: ObsidianVaultWriter) -> Optional[Path]:
    for attr in ("vault_path", "caminho_vault", "vault", "base_path"):
        valor = getattr(writer, attr, None)
        if valor:
            return Path(valor)
    return None


def _criar_cache_local(
    vault_path: Optional[str | Path] = None,
    sem_cache: bool = False,
    so_cache: bool = False,
) -> CacheLocalLLM:
    ativo = False if sem_cache else None
    return CacheLocalLLM(
        vault_path=vault_path,
        ativo=ativo,
        apenas_leitura=so_cache and not sem_cache,
    )


def processar_um_video(
    url: str,
    extrator: YouTubeExtractor,
    analyzer: VideoAnalyzer,
    writer: ObsidianVaultWriter,
    forcar: bool = False,
    data_leitura: Optional[str] = None,
    modo_conferencia: Optional[str] = None,
    vault_path: Optional[str | Path] = None,
    forcar_direto: bool = False,
    pasta_destino: Optional[Path] = None,
    nome_nota: Optional[str] = None,
    prefixo_nota: Optional[str] = None,
    registar_diario: bool = True,
    caminho_destino_resumo: Optional[Path] = None,
) -> bool:
    if not data_leitura:
        data_leitura = datetime.date.today().isoformat()

    caminho_cofre = Path(vault_path) if vault_path else _obter_vault_de_writer(writer)
    caminho_historico = _resolver_caminho_historico(caminho_cofre)

    video_id = extrair_id_youtube(url)
    historico = carregar_historico(caminho_historico)

    if deve_saltar(video_id, historico, forcar):
        return False

    print("\n=======================================================")
    print(f"▶️ A processar: {url}")
    print("=======================================================")

    dados_video = None
    estado_video = None
    try:
        print("1/3 📥 A recolher metadados e transcrição do YouTube...")
        dados_video = extrator.extrair_tudo(url)
        if not forcar_direto and (
            dados_video.get("is_live") or dados_video.get("live_status") in ("is_live", "is_upcoming")
        ):
            titulo = dados_video.get("titulo") or url
            print(
                f"⏭️ Transmissão ao vivo / instável detetada ({titulo}) — a saltar este vídeo "
                "para não bloquear o processamento (poderá ser tentado novamente mais tarde)."
            )
            return False
        print(f"    ✓ Título: {dados_video['titulo']}")
        print(f"    ✓ Canal: {dados_video['canal']}")
        if dados_video.get("transcricao"):
            print(f"    ✓ Transcrição: {len(dados_video['transcricao'].splitlines())} linhas")
        else:
            print("    ✓ Áudio capturado para processamento nativo")

        estado_video = analyzer.estado_pipeline.carregar(dados_video, forcar=forcar)
        analyzer.estado_pipeline.guardar(dados_video, estado_video, passo_concluido="metadados")

        duracao = dados_video.get("duracao_segundos") or 0
        tem_transcricao = bool(dados_video.get("transcricao"))

        # ------------------------------------------------------------------
        # Deteção e Processamento de Conferências / Múltiplas Palestras (Scout)
        # ------------------------------------------------------------------
        deve_verificar_scout = (
            modo_conferencia == "split"
            or (
                modo_conferencia != "unico"
                and duracao > config.LIMIAR_VIDEO_LONGO_SEGUNDOS
                and tem_transcricao
            )
        )

        if deve_verificar_scout:
            print("2/3 🧭 Vídeo longo detetado. A executar 'The Scout' para mapear a agenda da conferência...")
            try:
                agenda = analyzer.executar_scout(dados_video, forcar=forcar)
                eh_conf_mult = agenda.eh_conferencia and len(agenda.sessoes) > 1
                analyzer.estado_pipeline.registar_scout(
                    dados_video=dados_video,
                    estado=estado_video,
                    eh_conferencia=agenda.eh_conferencia,
                    nome_conferencia=agenda.nome_conferencia,
                    dia=agenda.dia,
                    dia_rotulo=agenda.dia_rotulo,
                    proximo_passo="processar_conferencia" if eh_conf_mult else "analisar",
                )

                if eh_conf_mult:
                    dia_rotulo = agenda.dia_rotulo or f"Dia {agenda.dia or 1}"
                    print(f"    ✓ Conferência detetada: '{agenda.nome_conferencia}' ({dia_rotulo})")
                    print(f"    ✓ Total de palestras identificadas: {len(agenda.sessoes)}")

                    caminho_moc = analyzer.processar_conferencia_completa(
                        dados_video, agenda, writer, data_leitura, forcar=forcar
                    )

                    analyzer.estado_pipeline.guardar(
                        dados_video,
                        estado_video,
                        passo_concluido="processar_conferencia",
                        concluido=True,
                        erro=None,
                    )

                    if video_id:
                        historico[video_id] = {
                            "titulo": f"{agenda.nome_conferencia} - {dia_rotulo}",
                            "canal": dados_video.get("canal"),
                            "url": url,
                            "data_leitura": data_leitura,
                            "nota": str(caminho_moc),
                            "tipo": "conferencia",
                            "total_palestras": len(agenda.sessoes),
                        }
                        gravar_historico(historico, caminho_historico)

                    print("\n🎉 Conferência integrada com sucesso no Obsidian!")
                    return True
                else:
                    print("    ℹ️ O Scout determinou que este vídeo é um conteúdo contínuo (não é conferência de múltiplos oradores).")
            except QuotaExhaustedError:
                raise
            except Exception as e_scout:
                print(f"    ⚠️ Scout encontrou erro ({e_scout}). A prosseguir com o pipeline normal...")
                if estado_video:
                    analyzer.estado_pipeline.guardar(
                        dados_video,
                        estado_video,
                        proximo_passo="analisar",
                        erro=f"scout_erro: {str(e_scout)}",
                    )

        # ------------------------------------------------------------------
        # Pipeline Normal (Vídeos curtos ou monólogos longos consolidados)
        # ------------------------------------------------------------------
        print("2/3 🧠 A analisar com Gemini Flash (extração de pessoas, livros, temas)...")
        analise = analyzer.analisar(dados_video, forcar=forcar)
        analyzer.estado_pipeline.guardar(
            dados_video,
            estado_video,
            passo_concluido="analisar",
            proximo_passo="escrever_nota",
        )
        print(f"    ✓ Título sugerido: {analise.titulo_sugerido}")
        print(f"    ✓ Pessoas identificadas: {len(analise.pessoas)}")
        print(f"    ✓ Obras/Livros citados: {len(analise.obras)}")
        print(f"    ✓ Organizações: {len(analise.organizacoes)}")
        print(f"    ✓ Artefactos: {len(analise.artefactos)}")
        print(f"    ✓ Temas: {len(analise.temas)}")
        if analise.capitulos:
            print(f"    ✓ Sessões/Capítulos: {len(analise.capitulos)}")

        print("3/3 📁 A gerar teia de notas no Obsidian Vault...")
        kwargs_salvar = {}
        if pasta_destino is not None:
            kwargs_salvar["pasta_destino"] = pasta_destino
        if nome_nota is not None:
            kwargs_salvar["nome_nota"] = nome_nota
        if prefixo_nota is not None:
            kwargs_salvar["prefixo_nota"] = prefixo_nota
        kwargs_salvar["registar_diario"] = registar_diario
        if caminho_destino_resumo is not None:
            kwargs_salvar["caminho_destino_resumo"] = caminho_destino_resumo
        caminho_nota = writer.salvar_video(
            dados_video,
            analise,
            data_leitura,
            **kwargs_salvar,
        )
        print(f"    ✓ Nota do vídeo criada em: {caminho_nota}")

        analyzer.estado_pipeline.guardar(
            dados_video,
            estado_video,
            passo_concluido="escrever_nota",
            concluido=True,
            erro=None,
        )

        # Regista no histórico para não repetir custos de API desnecessários
        if video_id:
            historico[video_id] = {
                "titulo": analise.titulo_sugerido,
                "canal": dados_video.get("canal"),
                "url": url,
                "data_leitura": data_leitura,
                "nota": str(caminho_nota),
            }
            gravar_historico(historico, caminho_historico)

        print("🎉 Concluído com sucesso!")
        return True
    except QuotaExhaustedError:
        raise  
    except Exception as e:
        print(f"❌ Erro ao processar o vídeo {url}: {str(e)}")
        logger.exception("Falha ao processar o vídeo %s", url)
        if dados_video:
            try:
                estado_recarregado = analyzer.estado_pipeline.carregar(dados_video)
                analyzer.estado_pipeline.guardar(
                    dados_video,
                    estado_recarregado,
                    erro=str(e),
                )
            except Exception:
                pass
        return False
    finally:
        # Garante que o áudio temporário é sempre apagado, mesmo em caso de erro
        if dados_video and dados_video.get("caminho_audio"):
            caminho_audio = dados_video["caminho_audio"]
            if os.path.exists(caminho_audio):
                try:
                    os.remove(caminho_audio)
                except Exception:
                    pass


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


def _resolver_catalogo_zotero(
    zotero_dir: Optional[str | Path] = None,
) -> Optional[CatalogoZotero]:
    """Carrega o catálogo Zotero de forma resiliente, devolvendo None se indisponível."""
    if not getattr(config, "ZOTERO_ATIVADO", True):
        return None

    destino = Path(zotero_dir) if zotero_dir else getattr(config, "ZOTERO_DATA_DIR", None)
    if not destino or not Path(destino).exists():
        return None

    try:
        catalogo = CatalogoZotero(zotero_dir=Path(destino))
        catalogo.carregar()
        return catalogo
    except Exception as exc:
        logger.warning("Catálogo Zotero ignorado por erro: %s", exc)
        return None


def menu_interativo(
    vault_path: str,
    sem_cache: bool = False,
    so_cache: bool = False,
    biblioteca_calibre: Optional[config.BibliotecaCalibreConfig] = None,
    validar_links: bool = True,
) -> None:
    global logger
    
    # O cofre já vem resolvido do main(); aqui só confirmamos.
    if not _validar_cofre(vault_path):
        raise SystemExit(f"ERRO: cofre inválido: {vault_path!r}")
    vault_path = str(Path(vault_path)) 

    bib_calibre = biblioteca_calibre or config.BIBLIOTECA_CALIBRE_PADRAO
    if bib_calibre is None:
        logger.info("Calibre desativado: nenhuma biblioteca configurada.")

    cache = _criar_cache_local(vault_path, sem_cache=sem_cache, so_cache=so_cache)
    extrator = YouTubeExtractor()
    analyzer = VideoAnalyzer(vault_path=vault_path, cache=cache)

    catalogo_zotero = _resolver_catalogo_zotero()
    writer = ObsidianVaultWriter(
        vault_path,
        validar_links=validar_links,
        biblioteca_calibre=bib_calibre,
        catalogo_zotero=catalogo_zotero,
    )

    while True:
        print("\n" + "=" * 50)
        print("🧠 YOUTUBE TO OBSIDIAN KNOWLEDGE GRAPH")
        print("=" * 50)
        print(f"📂 Cofre Atual: {os.path.abspath(vault_path)}")
        print(f"📚 Biblioteca Calibre: {bib_calibre.nome if bib_calibre else 'desativada'}")
        print("1. Processar 1 vídeo por URL (respeita histórico)")
        print("2. Processar lista de vídeos (lista_de_videos.txt)")
        print("3. Processar outro ficheiro de links")
        print("4. Mudar pasta do Vault do Obsidian")
        print("5. Ver fila de revisão de canonicalização (revisao.md)")
        print("6. Ver configuração da canonicalização")
        print("7. Ver / limpar cache local de respostas LLM")
        print("8. Mudar biblioteca do Calibre")
        print("9. Atualizar notas de Pessoas com catálogo Calibre")
        print("10. Sincronizar obras (Calibre + Zotero)")
        print("11. Processar coleção / playlist (MOC e vídeos)")
        print("0. Sair")
        print("=" * 50)

        opcao = input("Escolhe uma opção: ").strip()

        if opcao == "1":
            url = input("\nCola o link do YouTube: ").strip()
            if url:
                forcar_video = False
                video_id = extrair_id_youtube(url)
                if video_id:
                    caminho_hist = _resolver_caminho_historico(vault_path)
                    historico = carregar_historico(caminho_hist)
                    if video_id in historico:
                        titulo_antigo = historico[video_id].get("titulo", "Vídeo")
                        resp = input(
                            f"'{titulo_antigo}' já está no histórico. Reprocessar mesmo assim? [s/N]: "
                        ).strip().lower()
                        forcar_video = resp in ("s", "sim")
                processar_um_video(
                    url,
                    extrator,
                    analyzer,
                    writer,
                    vault_path=vault_path,
                    forcar=forcar_video,
                )
        elif opcao == "2":
            processar_ficheiro_lista(
                "lista_de_videos.txt", extrator, analyzer, writer, vault_path=vault_path
            )
        elif opcao == "3":
            caminho = input("\nNome do ficheiro de texto: ").strip()
            if caminho:
                processar_ficheiro_lista(
                    caminho, extrator, analyzer, writer, vault_path=vault_path
                )
        elif opcao == "4":
            novo_vault = input("\nNovo caminho para a pasta do teu Vault do Obsidian: ").strip()
            if novo_vault:
                try:
                    logger = configurar_logging(novo_vault)
                    vault_path = novo_vault
                    writer = ObsidianVaultWriter(
                        vault_path,
                        biblioteca_calibre=bib_calibre,
                        catalogo_zotero=catalogo_zotero,
                    )
                    cache = _criar_cache_local(vault_path, sem_cache=sem_cache, so_cache=so_cache)
                    if "analyzer" in locals() and analyzer is not None:
                        analyzer.vault_path = Path(vault_path)
                        analyzer.cache = cache
                    print(f"✓ Caminho do Vault atualizado para: {os.path.abspath(vault_path)}")
                except FileNotFoundError as exc:
                    print(f"! Erro ao configurar o novo Vault: {exc}")
        elif opcao == "5":
            mostrar_revisao_canonicalizacao(vault_path)
        elif opcao == "6":
            mostrar_config_canonicalizacao(vault_path)
        elif opcao == "7":
            mostrar_estatisticas_cache(cache)
            limpar_cache_local(cache, confirmar=True)
        elif opcao == "8":
            conhecidas = config.BIBLIOTECAS_CALIBRE_CONHECIDAS
            if conhecidas:
                print("\nBibliotecas conhecidas:")
                for idx, bib in enumerate(conhecidas, start=1):
                    print(f"  {idx}. {bib.nome} ({bib.caminho})")
            else:
                print("\nℹ️ Nenhuma biblioteca Calibre configurada.")
            escolha = input(
                "\nNúmero, nome ou caminho da biblioteca Calibre (Enter mantém atual): "
            ).strip()
            if escolha:
                if escolha.isdigit() and 1 <= int(escolha) <= len(conhecidas):
                    bib_calibre = conhecidas[int(escolha) - 1]
                else:
                    bib_calibre = _resolver_biblioteca_calibre(escolha) or bib_calibre

                writer = ObsidianVaultWriter(
                    vault_path,
                    validar_links=validar_links,
                    biblioteca_calibre=bib_calibre,
                    catalogo_zotero=catalogo_zotero,
                )
                if bib_calibre is not None:
                    print(f"✓ Biblioteca Calibre atualizada para: {bib_calibre.nome} ({bib_calibre.caminho})")
                else:
                    print("ℹ️ Calibre desativado.")
        elif opcao == "9":
            stats = writer.enriquecer_pessoas_existentes_calibre()
            print(
                f"✓ Pessoas verificadas: {stats['verificadas']} | "
                f"Com livros no Calibre: {stats['com_correspondencia']} | "
                f"Notas atualizadas: {stats['atualizadas']}"
            )
        elif opcao == "10":
            estado_path = resolver_caminho_estado_sincronizacao()
            ultima_desc = descrever_ultima_sincronizacao(
                estado_path, fallback_dias=DEFAULT_FALLBACK_DIAS
            )
            print(f"\n🔄 Última sincronização: {ultima_desc} ({estado_path.as_posix()})")
            resp = input("Executar sincronização agora? [S/n]: ").strip().lower()
            if resp in ("n", "nao", "não"):
                print("Sincronização cancelada.")
            else:
                resultado, estado_efetivo = executar_sincronizacao_obras_padrao(
                    writer, caminho_estado=estado_path
                )
                ha_alteracoes = bool(
                    resultado.reconciliacao.fichas_alteradas or resultado.fichas_criadas
                )
                print(
                    formatar_resumo_sincronizacao_obras(
                        resultado,
                        estado_efetivo,
                        incluir_ficheiros=ha_alteracoes,
                    )
                )
        elif opcao == "11":
            url_col = input("\nCola o link da playlist/coleção do YouTube: ").strip()
            if not url_col or not _url_tem_playlist(url_col):
                print("⚠️ URL inválido ou sem referência a playlist (`list=...`).")
                continue

            tipo_raw = (
                input("Tipo de coleção [playlist/disciplina/serie] (default: playlist): ")
                .strip()
                .lower()
            )
            tipo_col = tipo_raw if tipo_raw in ("playlist", "disciplina", "serie") else "playlist"
            nome_col = input("Nome da coleção (Enter para usar o da playlist): ").strip() or None
            codigo_col = input("Código da pasta (Enter para omitir, ex.: SO2026): ").strip() or None
            prefixo_col = input("Prefixo dos itens (Enter para omitir, ex.: Lição): ").strip() or None

            bonus_raw = input("Últimos N itens como bónus (default: 0): ").strip()
            bonus_col = int(bonus_raw) if bonus_raw.isdigit() else 0
            rotulo_col = "Bónus"
            if bonus_col > 0:
                rotulo_col = input("Rótulo dos bónus (default: Bónus): ").strip() or "Bónus"

            tags_raw = input("Tags extra separadas por espaços/vírgulas (Enter para omitir): ").strip()
            tags_col = [t.strip() for t in tags_raw.replace(",", " ").split() if t.strip()] or None

            proc_resp = input("Processar vídeos individuais após gerar o MOC? [s/N]: ").strip().lower()
            proc_videos = proc_resp in ("s", "sim")

            saltar_bonus_col = False
            max_videos_col = None
            if proc_videos:
                if bonus_col > 0:
                    saltar_resp = input("Saltar itens bónus? [s/N]: ").strip().lower()
                    saltar_bonus_col = saltar_resp in ("s", "sim")
                max_raw = input("Máximo de vídeos nesta sessão (Enter para todos): ").strip()
                if max_raw.isdigit() and int(max_raw) > 0:
                    max_videos_col = int(max_raw)

            try:
                processar_colecao(
                    url_col,
                    extrator,
                    analyzer,
                    writer,
                    tipo_colecao=tipo_col,
                    nome_colecao=nome_col,
                    codigo_pasta=codigo_col,
                    prefixo_item=prefixo_col,
                    bonus_ultimos=bonus_col,
                    rotulo_bonus=rotulo_col,
                    tags_extra=tags_col,
                    processar_videos=proc_videos,
                    saltar_bonus=saltar_bonus_col,
                    max_videos=max_videos_col,
                    vault_path=vault_path,
                )
            except Exception as exc:
                print(f"❌ Erro ao processar a coleção: {exc}")
        elif opcao == "0":
            print("\nAté breve!")
            break
        else:
            print("Opção inválida.")




def processar_colecao(
    url: str,
    extrator: YouTubeExtractor,
    analyzer: VideoAnalyzer,
    writer: ObsidianVaultWriter,
    *,
    tipo_colecao: str = "playlist",
    nome_colecao: Optional[str] = None,
    codigo_pasta: Optional[str] = None,
    prefixo_item: Optional[str] = None,
    bonus_ultimos: int = 0,
    rotulo_bonus: str = "Bónus",
    tags_extra: Optional[list[str]] = None,
    processar_videos: bool = False,
    saltar_bonus: bool = False,
    max_videos: Optional[int] = None,
    forcar: bool = False,
    modo_conferencia: Optional[str] = None,
    vault_path: Optional[str | Path] = None,
    data_leitura: Optional[str] = None,
) -> Path:
    """Extrai uma playlist/coleção, gera/atualiza o MOC na subpasta própria e processa os vídeos."""
    hoje = data_leitura or datetime.date.today().isoformat()
    print(f"\n📚 A extrair coleção/playlist do YouTube: {url}")
    dados_playlist = extrator.extrair_playlist(url)
    colecao = construir_colecao_moc(
        dados_playlist,
        tipo_colecao=tipo_colecao,
        nome=nome_colecao,
        codigo_pasta=codigo_pasta,
        prefixo_item=prefixo_item,
        bonus_ultimos=bonus_ultimos,
        rotulo_bonus=rotulo_bonus,
        tags_extra=tags_extra,
    )

    colecoes_writer = ColecoesWriter(writer)
    pasta_colecao = colecoes_writer.obter_pasta_colecao(colecao)
    caminho_moc_alvo = pasta_colecao / f"{colecoes_writer.nome_base_moc(colecao)}.md"
    ja_existia_moc = caminho_moc_alvo.exists()

    caminho_cofre = Path(vault_path) if vault_path else _obter_vault_de_writer(writer)
    caminho_historico = _resolver_caminho_historico(caminho_cofre)
    historico_inicial = carregar_historico(caminho_historico)

    if not forcar:
        for item in colecao.itens:
            vid_id = item.video_id or (extrair_id_youtube(item.url) if item.url else None)
            if not vid_id or vid_id not in historico_inicial:
                continue
            entrada_hist = historico_inicial[vid_id]
            nota_hist = entrada_hist.get("nota") if isinstance(entrada_hist, dict) else None
            caminho_hist = Path(nota_hist) if nota_hist else None
            item.estado = "processado"
            if caminho_hist:
                item.stem_nota = caminho_hist.stem
                if caminho_hist.exists():
                    colecoes_writer.vincular_nota_individual(caminho_hist, colecao, item)

    if not processar_videos:
        caminho_moc = colecoes_writer.salvar_ou_atualizar_moc(
            colecao,
            data_leitura=hoje,
            registar_diario=True,
        )
        print(f"    ✓ MOC da coleção criado/atualizado em: {caminho_moc}")
        return caminho_moc

    caminho_moc = colecoes_writer.salvar_ou_atualizar_moc(
        colecao,
        data_leitura=hoje,
        registar_diario=False,
    )

    limite = max_videos if (max_videos is None or max_videos > 0) else 0
    processados_sessao = 0

    try:
        for item in colecao.itens:
            if limite is not None and processados_sessao >= limite:
                print(f"⏸️ Limite da sessão atingido ({limite} vídeo(s)). Corre novamente para retomar.")
                break
            if saltar_bonus and getattr(item, "e_bonus", False):
                print(f"⏭️ A saltar bónus: {item.titulo}")
                if item.estado == "pendente":
                    item.estado = "ignorado"
                    caminho_moc = colecoes_writer.salvar_ou_atualizar_moc(
                        colecao,
                        data_leitura=hoje,
                        registar_diario=False,
                    )
                continue
            if not getattr(item, "url", None):
                item.estado = "erro"
                caminho_moc = colecoes_writer.salvar_ou_atualizar_moc(
                    colecao,
                    data_leitura=hoje,
                    registar_diario=False,
                )
                continue
            if item.estado == "processado" and not forcar:
                print(f"⏭️ Já processado anteriormente: {item.titulo}")
                continue

            stem_item = colecoes_writer.formatar_stem_item(colecao, item)
            if colecao.prefixo_item:
                prefixo_nota = f"{limpar_nome_ficheiro(colecao.prefixo_item)} {item.ordem:02d} - "
            else:
                prefixo_nota = f"{item.ordem:02d} - "

            fez = processar_um_video(
                item.url,
                extrator,
                analyzer,
                writer,
                forcar=forcar,
                data_leitura=hoje,
                modo_conferencia=modo_conferencia,
                vault_path=str(caminho_cofre) if caminho_cofre else None,
                pasta_destino=pasta_colecao,
                prefixo_nota=prefixo_nota,
                registar_diario=False,
                caminho_destino_resumo=caminho_moc,
            )

            vid_id = item.video_id or extrair_id_youtube(item.url)
            hist_atual = carregar_historico(caminho_historico)
            entrada_atual = hist_atual.get(vid_id) if vid_id else None
            nota_str = entrada_atual.get("nota") if isinstance(entrada_atual, dict) else None
            titulo_hist = entrada_atual.get("titulo") if isinstance(entrada_atual, dict) else None

            if fez:
                processados_sessao += 1
                item.estado = "processado"
                if titulo_hist:
                    item.titulo = titulo_hist
                caminho_nota = Path(nota_str) if nota_str else (pasta_colecao / f"{stem_item}.md")
                if caminho_nota.exists():
                    item.stem_nota = caminho_nota.stem
                    colecoes_writer.vincular_nota_individual(caminho_nota, colecao, item)
                else:
                    item.stem_nota = stem_item
            elif vid_id and vid_id in hist_atual:
                item.estado = "processado"
                if nota_str:
                    caminho_nota = Path(nota_str)
                    item.stem_nota = caminho_nota.stem
                    if caminho_nota.exists():
                        colecoes_writer.vincular_nota_individual(caminho_nota, colecao, item)
            else:
                item.estado = "erro"

            caminho_moc = colecoes_writer.salvar_ou_atualizar_moc(
                colecao,
                data_leitura=hoje,
                registar_diario=False,
            )
        logger.info(
            f"DIAG colecao_fim | itens={len(colecao.itens)} | "
            f"processados_sessao={processados_sessao} | "
            f"pasta={pasta_colecao} | moc={caminho_moc} | ja_existia={ja_existia_moc}"
        )
    finally:
        modo_diario = "continuacao" if ja_existia_moc else "início"
        caminho_moc = colecoes_writer.salvar_ou_atualizar_moc(
            colecao,
            data_leitura=hoje,
            modo_diario=modo_diario,
            registar_diario=True,
        )

    print(f"    ✓ MOC da coleção criado/atualizado em: {caminho_moc}")
    return caminho_moc


def _url_tem_playlist(url: str) -> bool:
    """Deteta se o URL contém referência a uma playlist/coleção do YouTube."""
    if not url:
        return False
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False

    caminho = (parsed.path or "").lower()
    if "/playlist" in caminho:
        return True

    qs = parse_qs(parsed.query or "")
    valores_list = [v.strip() for v in qs.get("list", []) if v and v.strip()]
    if not valores_list:
        return False

    # Ignora playlists especiais do sistema do YouTube se quiseres só coleções utilizador
    especiais_ignoradas = {"LL", "WL"}
    return any(v not in especiais_ignoradas for v in valores_list)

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
        help="Dias de recuo para novidades na primeira sincronização (default: 7)",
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
        help="Validar links externos ativos antes de gravar a nota (default: sim)",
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
        help="Tipo da coleção no MOC (default: playlist)",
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
    
    args = parser.parse_args()

    vault_path = _resolver_cofre(args.vault)
    try:
        logger = configurar_logging(str(vault_path))
    except Exception as exc:
        print(f"⚠️ Logging não configurado em {vault_path}: {exc}", file=sys.stderr)

    bib_calibre = _resolver_biblioteca_calibre(args.calibre)
    cache = _criar_cache_local(str(vault_path), sem_cache=args.sem_cache, so_cache=args.so_cache)
    extrator = YouTubeExtractor()
    analyzer = VideoAnalyzer(vault_path=str(vault_path), cache=cache)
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
            processar_um_video(
                args.url, extrator, analyzer, writer,
                forcar=args.forcar,
                modo_conferencia=modo_conf,
                vault_path=str(vault_path),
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
            )
        except QuotaExhaustedError as q:
            _imprimir_quota_esgotada(q)
            raise SystemExit(1)
        

if __name__ == "__main__":
    main()