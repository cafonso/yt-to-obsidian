"""Camada de serviços da aplicação (orquestração de vídeos, coleções, histórico e catálogos).

Isola a lógica de negócio da CLI (`main.py`) e da interface web (`app.py`).
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import parse_qs, urlparse

import config
from analyzer import QuotaExhaustedError, VideoAnalyzer
from cache_local import CacheLocalLLM, GestorEstadoPipeline
from extrator import YouTubeExtractor, extrair_id_youtube
from models import EstadoPipeline
from pkm_grouping_threads import (
    JsonThreadStateStore,
    ThreadNodeTask,
    ThreadState,
    run_resumable_thread,
)
from regras import deve_saltar
from utils import capturar_progresso, emitir_progresso
from vault.colecoes import ColecoesWriter, construir_colecao_moc
from vault.core import limpar_nome_ficheiro
from vault.videos import atualizar_cadeias_citacoes_no_cofre
from vault_writer import ObsidianVaultWriter
from zotero_catalogo import CatalogoZotero

logger = logging.getLogger("yt_obsidian")

NOME_HISTORICO = "historico_processados.json"


def resolver_caminho_historico(vault_path: Optional[str | Path] = None) -> Path:
    """Resolve o ficheiro de histórico para o cofre atual, com fallback para o cwd."""
    if vault_path:
        base_dir = Path(vault_path)
        if base_dir.exists() and base_dir.is_dir():
            return base_dir / NOME_HISTORICO
    return Path(NOME_HISTORICO)


def carregar_historico(caminho_historico: Path) -> dict:
    if caminho_historico.exists():
        try:
            return json.loads(caminho_historico.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning("Não foi possível ler o histórico '%s': %s", caminho_historico, e)
            return {}
    return {}


def gravar_historico(historico: dict, caminho_historico: Path) -> None:
    """Grava o ficheiro de histórico de forma atómica (ficheiro temporário + os.replace)."""
    tmp_path: Optional[Path] = None
    try:
        caminho_historico.parent.mkdir(parents=True, exist_ok=True)
        conteudo = json.dumps(historico, indent=2, ensure_ascii=False)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=caminho_historico.parent,
            prefix=f".{caminho_historico.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(conteudo)
            tmp_file.flush()
            try:
                os.fsync(tmp_file.fileno())
            except OSError:
                pass
        os.replace(tmp_path, caminho_historico)
        tmp_path = None
    except Exception as e:
        logger.warning("Não foi possível gravar o histórico '%s': %s", caminho_historico, e)
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def obter_vault_de_writer(writer: ObsidianVaultWriter) -> Optional[Path]:
    for attr in ("vault_path", "caminho_vault", "vault", "base_path"):
        valor = getattr(writer, attr, None)
        if valor:
            return Path(valor)
    return None


def criar_cache_local(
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


def classificar_estado_pipeline(estado: Optional[EstadoPipeline]) -> str:
    """Devolve um rótulo legível para o estado de execução de um vídeo."""
    if estado is None:
        return "—"
    if not estado.concluido:
        return "❌ Erro" if estado.erro_ultimo_passo else "⏳ Incompleto"
    if estado.degradado:
        return "⚡ Degradado"
    return "✅ Concluído"


def resumir_estados_pipeline(estados: list[EstadoPipeline]) -> dict[str, int]:
    """Agrega contadores de observabilidade sobre uma lista de `EstadoPipeline`."""
    concluidos = sum(1 for e in estados if e.concluido and not e.degradado)
    degradados = sum(1 for e in estados if e.concluido and e.degradado)
    com_erro = sum(1 for e in estados if not e.concluido and bool(e.erro_ultimo_passo))
    incompletos = sum(1 for e in estados if not e.concluido and not e.erro_ultimo_passo)
    return {
        "total": len(estados),
        "concluidos": concluidos,
        "degradados": degradados,
        "com_erro": com_erro,
        "incompletos": incompletos,
        "problemas": degradados + com_erro + incompletos,
    }


def listar_estados_pipeline(
    vault_path: Optional[str | Path] = None,
    *,
    apenas_problemas: bool = False,
) -> list[EstadoPipeline]:
    """Lista os estados persistidos do pipeline na cache do cofre (modo apenas leitura)."""
    cache = CacheLocalLLM(vault_path=vault_path, ativo=True, apenas_leitura=True)
    estados = GestorEstadoPipeline(cache).listar_estados()
    if apenas_problemas:
        estados = [
            e for e in estados
            if (not e.concluido) or e.degradado or bool(e.erro_ultimo_passo)
        ]
    return estados


def formatar_relatorio_estados_pipeline(
    estados: list[EstadoPipeline],
    *,
    apenas_problemas: bool = False,
) -> str:
    """Formata um resumo legível do estado do pipeline para saída CLI."""
    resumo = resumir_estados_pipeline(estados)
    if not estados:
        if apenas_problemas:
            return "✓ Nenhum vídeo incompleto, degradado ou com erro registado no estado do pipeline."
        return "ℹ️ Nenhum estado de pipeline encontrado na cache deste cofre."

    linhas = [
        "📊 Estado do Pipeline por Vídeo",
        (
            f"   Total: {resumo['total']} | "
            f"✅ Concluídos: {resumo['concluidos']} | "
            f"⚡ Degradados: {resumo['degradados']} | "
            f"⏳ Incompletos: {resumo['incompletos']} | "
            f"❌ Com erro: {resumo['com_erro']}"
        ),
        "",
    ]
    for e in estados:
        rotulo = classificar_estado_pipeline(e)
        titulo = (e.titulo or "(sem título)").strip()
        passos = " → ".join(e.passos_concluidos) if e.passos_concluidos else "nenhum"
        ts = (e.timestamp_ultima_execucao or "-")[:19].replace("T", " ")
        linhas.append(f"- {rotulo} [{e.video_id}] {titulo}")
        detalhe = f"  Passos: {passos}"
        if e.passo_seguinte:
            detalhe += f" | Próximo: {e.passo_seguinte}"
        detalhe += f" | Atualizado: {ts}"
        linhas.append(detalhe)
        if e.erro_ultimo_passo:
            linhas.append(f"  Último erro: {e.erro_ultimo_passo}")

    return "\n".join(linhas)


def resolver_biblioteca_calibre(
    valor: Optional[str] = None,
) -> Optional[config.BibliotecaCalibreConfig]:
    """Resolve uma biblioteca Calibre por nome conhecido ou caminho de pasta."""
    if not valor or not valor.strip():
        return config.BIBLIOTECA_CALIBRE_PADRAO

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


def _normalizar_caminho_zotero(caminho: Path) -> Path:
    """Aceita tanto a pasta de dados do Zotero como um caminho direto para `zotero.sqlite`."""
    if caminho.is_file() and caminho.name.casefold() == "zotero.sqlite":
        return caminho.parent
    return caminho


def resolver_biblioteca_zotero(
    valor: Optional[str] = None,
) -> Optional[config.BibliotecaZoteroConfig]:
    """Resolve uma base de dados Zotero por nome conhecido, caminho de pasta/`zotero.sqlite` ou 'desativado'."""
    if not valor or not valor.strip():
        if not getattr(config, "ZOTERO_ATIVADO", True):
            return None
        padrao = getattr(config, "BIBLIOTECA_ZOTERO_PADRAO", None)
        if padrao is not None:
            return padrao
        zotero_dir = getattr(config, "ZOTERO_DATA_DIR", None)
        if zotero_dir:
            caminho_padrao = _normalizar_caminho_zotero(Path(zotero_dir))
            return config.BibliotecaZoteroConfig(nome="Principal", caminho=caminho_padrao)
        return None

    termo = valor.strip()
    termo_cf = termo.casefold()
    if termo_cf in {"desativado", "desativada", "none", "off", "nenhum", "nenhuma"}:
        return None

    for bib in getattr(config, "BIBLIOTECAS_ZOTERO_CONHECIDAS", ()):
        if bib.nome.casefold() == termo_cf:
            return bib

    caminho = _normalizar_caminho_zotero(Path(termo))
    if not caminho.exists():
        logger.warning("Base de dados Zotero indicada não existe: %s", caminho)
        return None
    nome = caminho.name or str(caminho)
    return config.BibliotecaZoteroConfig(nome=nome, caminho=caminho)


def resolver_catalogo_zotero(
    zotero_dir: Optional[str | Path | config.BibliotecaZoteroConfig] = None,
) -> Optional[CatalogoZotero]:
    """Carrega o catálogo Zotero de forma resiliente, devolvendo None se indisponível."""
    if zotero_dir is not None:
        if isinstance(zotero_dir, config.BibliotecaZoteroConfig):
            destino: Optional[Path] = _normalizar_caminho_zotero(zotero_dir.caminho)
        else:
            destino = _normalizar_caminho_zotero(Path(zotero_dir))
    else:
        if not getattr(config, "ZOTERO_ATIVADO", True):
            return None
        padrao = getattr(config, "ZOTERO_DATA_DIR", None)
        destino = _normalizar_caminho_zotero(Path(padrao)) if padrao else None

    if not destino or not destino.exists():
        return None

    try:
        catalogo = CatalogoZotero(zotero_dir=destino)
        catalogo.carregar()
        return catalogo
    except Exception as exc:
        logger.warning("Catálogo Zotero ignorado por erro: %s", exc)
        return None


def url_tem_playlist(url: str) -> bool:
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

    especiais_ignoradas = {"LL", "WL"}
    return any(v not in especiais_ignoradas for v in valores_list)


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
    profundidade_citacoes: Optional[int] = None,
    on_progresso: Optional[Callable[[str], None]] = None,
) -> bool:
    with capturar_progresso(on_progresso):
        return _processar_um_video_impl(
            url=url,
            extrator=extrator,
            analyzer=analyzer,
            writer=writer,
            forcar=forcar,
            data_leitura=data_leitura,
            modo_conferencia=modo_conferencia,
            vault_path=vault_path,
            forcar_direto=forcar_direto,
            pasta_destino=pasta_destino,
            nome_nota=nome_nota,
            prefixo_nota=prefixo_nota,
            registar_diario=registar_diario,
            caminho_destino_resumo=caminho_destino_resumo,
            profundidade_citacoes=profundidade_citacoes,
        )


def _processar_um_video_impl(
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
    profundidade_citacoes: Optional[int] = None,
) -> bool:
    if not data_leitura:
        data_leitura = datetime.date.today().isoformat()

    caminho_cofre = Path(vault_path) if vault_path else obter_vault_de_writer(writer)
    caminho_historico = resolver_caminho_historico(caminho_cofre)

    video_id = extrair_id_youtube(url)
    historico = carregar_historico(caminho_historico)

    if deve_saltar(video_id, historico, forcar):
        return False

    emitir_progresso("\n=======================================================")
    emitir_progresso(f"▶️ A processar: {url}")
    emitir_progresso("=======================================================")

    dados_video = None
    estado_video = None
    try:
        emitir_progresso("1/3 📥 A recolher metadados e transcrição do YouTube...")
        dados_video = extrator.extrair_tudo(url)
        if not forcar_direto and (
            dados_video.get("is_live") or dados_video.get("live_status") in ("is_live", "is_upcoming")
        ):
            titulo = dados_video.get("titulo") or url
            emitir_progresso(
                f"⏭️ Transmissão ao vivo / instável detetada ({titulo}) — a saltar este vídeo "
                "para não bloquear o processamento (poderá ser tentado novamente mais tarde).",
                nivel=logging.WARNING,
            )
            return False
        emitir_progresso(f"    ✓ Título: {dados_video['titulo']}")
        emitir_progresso(f"    ✓ Canal: {dados_video['canal']}")
        if dados_video.get("transcricao"):
            emitir_progresso(f"    ✓ Transcrição: {len(dados_video['transcricao'].splitlines())} linhas")
        else:
            emitir_progresso("    ✓ Áudio capturado para processamento nativo")

        estado_video = analyzer.estado_pipeline.carregar(dados_video, forcar=forcar)
        analyzer.estado_pipeline.guardar(dados_video, estado_video, passo_concluido="metadados")

        duracao = dados_video.get("duracao_segundos") or 0
        tem_transcricao = bool(dados_video.get("transcricao"))

        deve_verificar_scout = (
            modo_conferencia == "split"
            or (
                modo_conferencia != "unico"
                and duracao > config.LIMIAR_VIDEO_LONGO_SEGUNDOS
                and tem_transcricao
            )
        )

        if deve_verificar_scout:
            emitir_progresso("2/3 🧭 Vídeo longo detetado. A executar 'The Scout' para mapear a agenda da conferência...")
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
                    emitir_progresso(f"    ✓ Conferência detetada: '{agenda.nome_conferencia}' ({dia_rotulo})")
                    emitir_progresso(f"    ✓ Total de palestras identificadas: {len(agenda.sessoes)}")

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

                    emitir_progresso("\n🎉 Conferência integrada com sucesso no Obsidian!")
                    return True
                else:
                    emitir_progresso("    ℹ️ O Scout determinou que este vídeo é um conteúdo contínuo (não é conferência de múltiplos oradores).")
            except QuotaExhaustedError:
                raise
            except Exception as e_scout:
                emitir_progresso(
                    f"    ⚠️ Scout encontrou erro ({e_scout}). A prosseguir com o pipeline normal...",
                    nivel=logging.WARNING,
                )
                if estado_video:
                    analyzer.estado_pipeline.guardar(
                        dados_video,
                        estado_video,
                        proximo_passo="analisar",
                        erro=f"scout_erro: {str(e_scout)}",
                    )

        emitir_progresso("2/3 🧠 A analisar com Gemini Flash (extração de pessoas, livros, temas)...")
        analise = analyzer.analisar(dados_video, forcar=forcar)
        analyzer.estado_pipeline.guardar(
            dados_video,
            estado_video,
            passo_concluido="analisar",
            proximo_passo="escrever_nota",
        )
        emitir_progresso(f"    ✓ Título sugerido: {analise.titulo_sugerido}")
        emitir_progresso(f"    ✓ Pessoas identificadas: {len(analise.pessoas)}")
        emitir_progresso(f"    ✓ Obras/Livros citados: {len(analise.obras)}")
        emitir_progresso(f"    ✓ Organizações: {len(analise.organizacoes)}")
        emitir_progresso(f"    ✓ Artefactos: {len(analise.artefactos)}")
        emitir_progresso(f"    ✓ Temas: {len(analise.temas)}")
        if analise.capitulos:
            emitir_progresso(f"    ✓ Sessões/Capítulos: {len(analise.capitulos)}")

        emitir_progresso("3/3 📁 A gerar teia de notas no Obsidian Vault...")
        kwargs_salvar: dict[str, Any] = {}
        if pasta_destino is not None:
            kwargs_salvar["pasta_destino"] = pasta_destino
        if nome_nota is not None:
            kwargs_salvar["nome_nota"] = nome_nota
        if prefixo_nota is not None:
            kwargs_salvar["prefixo_nota"] = prefixo_nota
        kwargs_salvar["registar_diario"] = registar_diario
        if caminho_destino_resumo is not None:
            kwargs_salvar["caminho_destino_resumo"] = caminho_destino_resumo
        if profundidade_citacoes is not None:
            kwargs_salvar["profundidade_citacoes"] = profundidade_citacoes
        caminho_nota = writer.salvar_video(
            dados_video,
            analise,
            data_leitura,
            **kwargs_salvar,
        )
        emitir_progresso(f"    ✓ Nota do vídeo criada em: {caminho_nota}")

        analyzer.estado_pipeline.guardar(
            dados_video,
            estado_video,
            passo_concluido="escrever_nota",
            concluido=True,
            erro=None,
        )

        if video_id:
            historico[video_id] = {
                "titulo": analise.titulo_sugerido,
                "canal": dados_video.get("canal"),
                "url": url,
                "data_leitura": data_leitura,
                "nota": str(caminho_nota),
            }
            gravar_historico(historico, caminho_historico)

        emitir_progresso("🎉 Concluído com sucesso!")
        return True
    except QuotaExhaustedError:
        raise
    except Exception as e:
        emitir_progresso(f"❌ Erro ao processar o vídeo {url}: {str(e)}", nivel=logging.ERROR)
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
        if dados_video and dados_video.get("caminho_audio"):
            caminho_audio = dados_video["caminho_audio"]
            if os.path.exists(caminho_audio):
                try:
                    os.remove(caminho_audio)
                except Exception:
                    pass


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
    profundidade_citacoes: Optional[int] = None,
    on_progresso: Optional[Callable[[str], None]] = None,
) -> Path:
    """Extrai uma playlist/coleção, gera/atualiza o MOC na subpasta própria e processa os vídeos."""
    with capturar_progresso(on_progresso):
        return _processar_colecao_impl(
            url,
            extrator,
            analyzer,
            writer,
            tipo_colecao=tipo_colecao,
            nome_colecao=nome_colecao,
            codigo_pasta=codigo_pasta,
            prefixo_item=prefixo_item,
            bonus_ultimos=bonus_ultimos,
            rotulo_bonus=rotulo_bonus,
            tags_extra=tags_extra,
            processar_videos=processar_videos,
            saltar_bonus=saltar_bonus,
            max_videos=max_videos,
            forcar=forcar,
            modo_conferencia=modo_conferencia,
            vault_path=vault_path,
            data_leitura=data_leitura,
            profundidade_citacoes=profundidade_citacoes,
        )


def _processar_colecao_impl(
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
    profundidade_citacoes: Optional[int] = None,
) -> Path:
    hoje = data_leitura or datetime.date.today().isoformat()
    emitir_progresso(f"\n📚 A extrair coleção/playlist do YouTube: {url}")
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

    caminho_cofre = Path(vault_path) if vault_path else obter_vault_de_writer(writer)
    caminho_historico = resolver_caminho_historico(caminho_cofre)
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
        emitir_progresso(f"    ✓ MOC da coleção criado/atualizado em: {caminho_moc}")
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
                emitir_progresso(f"⏸️ Limite da sessão atingido ({limite} vídeo(s)). Corre novamente para retomar.")
                break
            if saltar_bonus and getattr(item, "e_bonus", False):
                emitir_progresso(f"⏭️ A saltar bónus: {item.titulo}")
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
                emitir_progresso(f"⏭️ Já processado anteriormente: {item.titulo}")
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
                profundidade_citacoes=profundidade_citacoes,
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
    finally:
        modo_diario = "continuacao" if ja_existia_moc else "início"
        caminho_moc = colecoes_writer.salvar_ou_atualizar_moc(
            colecao,
            data_leitura=hoje,
            modo_diario=modo_diario,
            registar_diario=True,
        )

    emitir_progresso(f"    ✓ MOC da coleção criado/atualizado em: {caminho_moc}")
    return caminho_moc


def atualizar_cadeias_citacoes(
    vault_path: Optional[str | Path] = None,
    max_depth: Optional[int] = None,
    writer: Optional[ObsidianVaultWriter] = None,
) -> dict[str, int]:
    """Atualiza a secção '## 🕸️ Cadeia de Vídeos Citados' nas notas existentes do cofre."""
    destino_vault = Path(vault_path) if vault_path else (obter_vault_de_writer(writer) if writer else None)
    if destino_vault is None:
        raise ValueError("Nenhum cofre indicado para atualizar a cadeia de citações.")

    pasta_videos = (
        getattr(writer, "pasta_videos", None) if writer is not None else None
    ) or (destino_vault / "Videos")
    prof = max_depth if max_depth is not None else getattr(config, "PROFUNDIDADE_CITACOES_PADRAO", 2)
    escrever_fn = getattr(writer, "_escrever_atomico", None) if writer is not None else None
    return atualizar_cadeias_citacoes_no_cofre(
        Path(pasta_videos),
        max_depth=prof,
        escrever_fn=escrever_fn,
    )


_PADRAO_URL_YT_TEXTO = re.compile(
    r"https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\s)\]>]*?v=|shorts/|embed/)|youtu\.be/)([A-Za-z0-9_-]{11})"
)
_PADRAO_WIKILINK_TEXTO = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]+)?\]\]")


class _LimiteSessaoFio(Exception):
    """Interrompe a travessia do fio mantendo o próximo nó pendente para retoma."""


def _extrair_ids_citados_nota_ou_desc(
    vid_id: str,
    historico: dict,
    stem_para_id: dict[str, str],
    descricao: str = "",
) -> list[str]:
    encontrados: list[str] = []
    vistos: set[str] = set()

    def _adicionar(candidato: str) -> None:
        if candidato and candidato != vid_id and candidato not in vistos:
            encontrados.append(candidato)
            vistos.add(candidato)

    entrada = historico.get(vid_id)
    nota_str = entrada.get("nota") if isinstance(entrada, dict) else None
    if nota_str:
        caminho_nota = Path(nota_str)
        if caminho_nota.exists():
            try:
                texto = caminho_nota.read_text(encoding="utf-8")
            except OSError:
                texto = ""
            if texto:
                match_fm = re.match(r"^---\r?\n([\s\S]*?)\r?\n---", texto)
                if match_fm:
                    for match_w in _PADRAO_WIKILINK_TEXTO.finditer(match_fm.group(1)):
                        alvo_id = stem_para_id.get(match_w.group(1).strip())
                        if alvo_id:
                            _adicionar(alvo_id)
                match_sec = re.search(
                    r"(?m)^##\s+🎬\s+Vídeos Citados / Referenciados\s*\r?\n([\s\S]*?)(?=\r?\n---\s*\r?\n+##\s+|\r?\n##\s+|\Z)",
                    texto,
                )
                if match_sec:
                    for match_u in _PADRAO_URL_YT_TEXTO.finditer(match_sec.group(1)):
                        _adicionar(match_u.group(1))
                    for match_w in _PADRAO_WIKILINK_TEXTO.finditer(match_sec.group(1)):
                        alvo_id = stem_para_id.get(match_w.group(1).strip())
                        if alvo_id:
                            _adicionar(alvo_id)

    if descricao:
        for match_u in _PADRAO_URL_YT_TEXTO.finditer(descricao):
            _adicionar(match_u.group(1))

    return encontrados


def processar_fio_mesmo_canal(
    url: str,
    extrator: YouTubeExtractor,
    analyzer: VideoAnalyzer,
    writer: ObsidianVaultWriter,
    *,
    max_depth: Optional[int] = None,
    max_videos: Optional[int] = None,
    forcar: bool = False,
    modo_conferencia: Optional[str] = None,
    vault_path: Optional[str | Path] = None,
    data_leitura: Optional[str] = None,
    pausa_entre_videos: Optional[float] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    on_progresso: Optional[Callable[[str], None]] = None,
) -> ThreadState | None:
    """Segue e processa automaticamente vídeos citados do mesmo canal (retomável).

    Usa `pkm_grouping_threads.run_resumable_thread` com estado em `<vault>/.fios_meada/`
    e atualiza a secção reticular `## 🕸️ Cadeia de Vídeos Citados` no fim.
    """
    with capturar_progresso(on_progresso):
        return _processar_fio_mesmo_canal_impl(
            url,
            extrator,
            analyzer,
            writer,
            max_depth=max_depth,
            max_videos=max_videos,
            forcar=forcar,
            modo_conferencia=modo_conferencia,
            vault_path=vault_path,
            data_leitura=data_leitura,
            pausa_entre_videos=pausa_entre_videos,
            sleep_fn=sleep_fn,
        )


def _processar_fio_mesmo_canal_impl(
    url: str,
    extrator: YouTubeExtractor,
    analyzer: VideoAnalyzer,
    writer: ObsidianVaultWriter,
    *,
    max_depth: Optional[int] = None,
    max_videos: Optional[int] = None,
    forcar: bool = False,
    modo_conferencia: Optional[str] = None,
    vault_path: Optional[str | Path] = None,
    data_leitura: Optional[str] = None,
    pausa_entre_videos: Optional[float] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> ThreadState | None:
    root_video_id = extrair_id_youtube(url)
    if not root_video_id:
        raise ValueError(f"URL de vídeo YouTube inválido para fio de citações: {url!r}")

    prof_max = (
        max_depth
        if max_depth is not None
        else getattr(config, "PROFUNDIDADE_CITACOES_PADRAO", 2)
    )
    caminho_cofre = Path(vault_path) if vault_path else obter_vault_de_writer(writer)
    caminho_historico = resolver_caminho_historico(caminho_cofre)
    pasta_estado = (caminho_cofre / ".fios_meada") if caminho_cofre else Path(".fios_meada")
    store = JsonThreadStateStore(pasta_estado)
    thread_id = f"fio_{root_video_id}"

    cache_canais: dict[str, Optional[str]] = {}
    cache_desc: dict[str, str] = {}

    def _carregar_meta(vid_id: str) -> tuple[Optional[str], str]:
        if vid_id in cache_canais:
            return cache_canais[vid_id], cache_desc.get(vid_id, "")
        url_vid = f"https://www.youtube.com/watch?v={vid_id}"
        try:
            meta = extrator.obter_metadados(url_vid)
        except Exception as exc:
            logger.warning("Não foi possível obter metadados de '%s': %s", vid_id, exc)
            cache_canais[vid_id] = None
            cache_desc[vid_id] = ""
            return None, ""
        canal_id = (meta.get("canal_id") or meta.get("canal") or "").strip() or None
        desc = meta.get("descricao") or ""
        cache_canais[vid_id] = canal_id
        cache_desc[vid_id] = desc
        return canal_id, desc

    root_channel_id, _ = _carregar_meta(root_video_id)
    if not root_channel_id:
        raise ValueError(f"Não foi possível determinar o canal de origem de {url!r}")

    def _get_channel_id(vid_id: str) -> Optional[str]:
        hist = carregar_historico(caminho_historico)
        entrada = hist.get(vid_id)
        if isinstance(entrada, dict) and entrada.get("canal_id"):
            return str(entrada["canal_id"]).strip() or None
        canal_id, _ = _carregar_meta(vid_id)
        return canal_id

    def _extract_cited_ids(vid_id: str) -> list[str]:
        hist = carregar_historico(caminho_historico)
        stem_para_id = {
            Path(info["nota"]).stem: vid
            for vid, info in hist.items()
            if isinstance(info, dict) and info.get("nota")
        }
        _, desc = _carregar_meta(vid_id)
        return _extrair_ids_citados_nota_ou_desc(vid_id, hist, stem_para_id, descricao=desc)

    processados_sessao = 0
    limite = max_videos if (max_videos is None or max_videos > 0) else 0
    pausa_efetiva = max(
        0.0,
        float(
            pausa_entre_videos
            if pausa_entre_videos is not None
            else getattr(config, "PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS", 120.0)
        ),
    )

    def _process_node(tarefa: ThreadNodeTask) -> None:
        nonlocal processados_sessao
        if limite is not None and processados_sessao >= limite:
            emitir_progresso(
                f"⏸️ Limite da sessão atingido no fio ({limite} vídeo(s)). "
                "Corre novamente para retomar."
            )
            raise _LimiteSessaoFio()

        forcar_no = forcar and tarefa.depth == 0
        hist_atual = carregar_historico(caminho_historico)
        vai_saltar = deve_saltar(tarefa.video_id, hist_atual, forcar_no)

        if processados_sessao > 0 and pausa_efetiva > 0 and not vai_saltar:
            emitir_progresso(
                f"    ⏳ Pausa de {pausa_efetiva:.0f}s antes do próximo vídeo do fio "
                f"({tarefa.video_id}) para evitar limite 429..."
            )
            sleep_fn(pausa_efetiva)

        url_no = f"https://www.youtube.com/watch?v={tarefa.video_id}"
        emitir_progresso(
            f"\n🕸️ [Fio camada {tarefa.depth}/{prof_max}] A verificar: {url_no}"
        )
        fez = processar_um_video(
            url_no,
            extrator,
            analyzer,
            writer,
            forcar=forcar_no,
            data_leitura=data_leitura,
            modo_conferencia=modo_conferencia,
            vault_path=str(caminho_cofre) if caminho_cofre else None,
            profundidade_citacoes=prof_max,
        )
        if fez:
            processados_sessao += 1

    try:
        estado_final = run_resumable_thread(
            store=store,
            thread_id=thread_id,
            root_video_id=root_video_id,
            root_channel_id=root_channel_id,
            max_depth=prof_max,
            get_channel_id=_get_channel_id,
            extract_cited_ids=_extract_cited_ids,
            process_node=_process_node,
            save_every_node=True,
        )
    except _LimiteSessaoFio:
        estado_final = store.load(thread_id)
    finally:
        if caminho_cofre is not None and prof_max >= 2:
            stats_cad = atualizar_cadeias_citacoes(
                vault_path=caminho_cofre,
                max_depth=prof_max,
                writer=writer,
            )
            emitir_progresso(
                f"    🕸️ Cadeias reticulares atualizadas: {stats_cad['atualizadas']} "
                f"nota(s) alterada(s) ({stats_cad['com_cadeia']} com nível ≥ 2)."
            )

    return estado_final
