"""Pipeline Map-Reduce para análise de vídeos longos (texto ou áudio)."""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Dict, List, Optional

import config
from extrator import formatar_tempo
from llm_cliente import QuotaExhaustedError
from models import AnaliseVideo, SegmentoAnalise, SinteseGlobal

try:
    from google.genai import types as _genai_types
except ImportError:  # pragma: no cover
    _genai_types = None

types: Any = _genai_types


def fatiar_transcricao(
    blocos: List[Dict[str, Any]],
    capitulos_originais: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Divide a transcrição em segmentos temporais (~30 minutos) respeitando capítulos se existirem."""
    duracao_chunk = config.DURACAO_CHUNK_SEGUNDOS
    if not blocos:
        return []

    if capitulos_originais and len(capitulos_originais) > 1:
        segmentos = []
        chunk_caps = []
        duracao_acumulada = 0

        for cap in capitulos_originais:
            st = cap.get("start_time", 0)
            et = cap.get("end_time", st)
            dur_cap = et - st
            chunk_caps.append(cap)
            duracao_acumulada += dur_cap

            if duracao_acumulada >= duracao_chunk:
                inicio_s = chunk_caps[0]["start_time"]
                fim_s = chunk_caps[-1]["end_time"]
                blocos_fatia = [b for b in blocos if inicio_s <= b["start"] < fim_s]
                if blocos_fatia:
                    texto = "\n".join([f"{formatar_tempo(b['start'])} {b['text']}" for b in blocos_fatia])
                    titulos_caps = " / ".join([c.get("title", "") for c in chunk_caps if c.get("title")])
                    segmentos.append({
                        "ts_inicio": formatar_tempo(inicio_s),
                        "ts_fim": formatar_tempo(fim_s),
                        "titulo_sugerido": titulos_caps,
                        "texto": texto,
                    })
                chunk_caps = []
                duracao_acumulada = 0

        if chunk_caps:
            inicio_s = chunk_caps[0]["start_time"]
            fim_s = chunk_caps[-1].get("end_time") or blocos[-1]["start"]
            blocos_fatia = [b for b in blocos if inicio_s <= b["start"]]
            if blocos_fatia:
                texto = "\n".join([f"{formatar_tempo(b['start'])} {b['text']}" for b in blocos_fatia])
                titulos_caps = " / ".join([c.get("title", "") for c in chunk_caps if c.get("title")])
                segmentos.append({
                    "ts_inicio": formatar_tempo(inicio_s),
                    "ts_fim": formatar_tempo(fim_s),
                    "titulo_sugerido": titulos_caps,
                    "texto": texto,
                })
        if segmentos:
            return segmentos

    segmentos = []
    chunk_atual = []
    tempo_inicio_chunk = blocos[0]["start"]

    for b in blocos:
        chunk_atual.append(b)
        tempo_decorrido = b["start"] - tempo_inicio_chunk

        if tempo_decorrido >= duracao_chunk:
            tempo_fim_chunk = b["start"] + b.get("duration", 0)
            texto_formatado = "\n".join([f"{formatar_tempo(x['start'])} {x['text']}" for x in chunk_atual])
            segmentos.append({
                "ts_inicio": formatar_tempo(tempo_inicio_chunk),
                "ts_fim": formatar_tempo(tempo_fim_chunk),
                "titulo_sugerido": None,
                "texto": texto_formatado,
            })
            chunk_atual = []
            tempo_inicio_chunk = tempo_fim_chunk

    if chunk_atual:
        tempo_fim_chunk = chunk_atual[-1]["start"] + chunk_atual[-1].get("duration", 0)
        texto_formatado = "\n".join([f"{formatar_tempo(x['start'])} {x['text']}" for x in chunk_atual])
        segmentos.append({
            "ts_inicio": formatar_tempo(tempo_inicio_chunk),
            "ts_fim": formatar_tempo(tempo_fim_chunk),
            "titulo_sugerido": None,
            "texto": texto_formatado,
        })

    return segmentos


def analisar_segmento(
    analyzer: Any,
    dados_video: Dict[str, Any],
    segmento: Dict[str, Any],
    idx: int,
    total: int,
    instrucoes_comuns: str,
    forcar: bool = False,
) -> SegmentoAnalise:
    """Executa a extração estruturada de um segmento específico (texto ou áudio) de vídeo longo."""
    ts_inicio = segmento["ts_inicio"]
    ts_fim = segmento["ts_fim"]
    texto_segmento = segmento.get("texto")
    caminho_audio_chunk = segmento.get("caminho_audio_chunk")
    dica_titulo = (
        f"\n- Tema/Capítulo sugerido nos metadados: {segmento['titulo_sugerido']}"
        if segmento.get("titulo_sugerido")
        else ""
    )

    assinatura_fonte = (
        f"txt:{analyzer.cache.hash_texto(texto_segmento)}"
        if texto_segmento
        else f"aud:{analyzer.cache.hash_ficheiro(caminho_audio_chunk)}"
    )
    assinatura = analyzer.cache.hash_texto(
        f"{ts_inicio}|{ts_fim}|{dica_titulo}|{assinatura_fonte}|{instrucoes_comuns}"
    )
    chave = analyzer.cache.gerar_chave(
        etapa="segmento",
        identificador=f"{analyzer._id_video_cache(dados_video)}|bloco_{idx}_de_{total}",
        modelo=analyzer.model_name,
        assinatura_conteudo=assinatura,
    )

    cached = analyzer.cache.obter(chave, SegmentoAnalise, ignorar_leitura=forcar)
    if cached is not None:
        print(f"    ⚡ Cache hit no bloco {idx}/{total} ({ts_inicio} a {ts_fim})", flush=True)
        return cached

    fonte_bloco = (
        f"TRANSCRIÇÃO DESTE BLOCO ({ts_inicio} a {ts_fim}):\n{texto_segmento}"
        if texto_segmento
        else f"FONTE: Ouve atentamente o ficheiro de áudio anexado correspondente ao intervalo {ts_inicio} a {ts_fim}."
    )

    prompt = f"""
És um assistente especializado em Gestão de Conhecimento Pessoal (PKM) e síntese técnica para o Obsidian.
Estás a analisar o BLOCO {idx}/{total} de um evento técnico longo ou conferência no YouTube.

CONTEXTO GLOBAL DO VÍDEO:
- Título do Vídeo: {dados_video.get('titulo')}
- Canal: {dados_video.get('canal')}
- Intervalo deste Bloco: {ts_inicio} a {ts_fim}{dica_titulo}

{fonte_bloco}

{instrucoes_comuns}
"""
    config_obj = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=SegmentoAnalise,
        temperature=0.2,
    )

    arquivo_google = None
    conteudos = [prompt]

    try:
        if caminho_audio_chunk and os.path.exists(caminho_audio_chunk):
            arquivo_google = analyzer.client.files.upload(file=caminho_audio_chunk)
            conteudos.append(arquivo_google)

        resp = analyzer._chamar_com_fallback(analyzer.model_name, conteudos, config_obj)

        if not resp or not resp.parsed:
            raise ValueError(f"Falha ao analisar o bloco {idx}/{total}.")

        resultado: SegmentoAnalise = resp.parsed
        analyzer.cache.guardar(
            chave,
            resultado,
            meta={"etapa": "segmento", "bloco": idx, "total": total, "modelo": analyzer.model_name},
        )
        return resultado
    finally:
        if arquivo_google:
            try:
                analyzer.client.files.delete(name=arquivo_google.name)
            except Exception:
                pass


def consolidar_segmentos(
    analyzer: Any,
    dados_video: Dict[str, Any],
    segmentos_analisados: List[SegmentoAnalise],
    forcar: bool = False,
    criar_canonicalizer_fn: Optional[Callable[[Any], Any]] = None,
    desduplicar_strings_fn: Optional[Callable[[List[str]], List[str]]] = None,
    desduplicar_videos_citados_fn: Optional[Callable[[list], list]] = None,
) -> AnaliseVideo:
    """Funde as entidades recolhidas em todos os blocos e gera o resumo executivo global (Reduce)."""
    todas_pessoas = []
    todas_obras = []
    todas_orgs = []
    todos_artefactos = []
    todos_temas = []
    todas_metricas = []
    todas_tensoes = []
    todas_agendas = []
    todos_recursos = []
    capitulos = []
    todos_videos_citados = []

    resumo_blocos_texto_lista = []
    takeaways_fallback = []

    for seg in segmentos_analisados:
        todas_pessoas.extend(seg.pessoas)
        todas_obras.extend(seg.obras)
        todas_orgs.extend(seg.organizacoes)
        todos_artefactos.extend(seg.artefactos)
        todos_temas.extend(seg.temas)
        todas_metricas.extend(seg.metricas_e_numeros)
        todas_tensoes.extend(seg.tensoes_e_riscos)
        todas_agendas.extend(seg.agenda_e_previsoes)
        todos_recursos.extend(seg.recursos_e_links)
        todos_videos_citados.extend(getattr(seg, "videos_citados", []) or [])

        oradores_str = (
            f" _(Oradores: {', '.join(seg.oradores_ou_apresentadores)})_"
            if seg.oradores_ou_apresentadores
            else ""
        )
        takeaways_str = "\n    * " + "\n    * ".join(seg.takeaways_bloco) if seg.takeaways_bloco else ""
        bloco_cap = (
            f"**{seg.timestamp_inicio} - {seg.timestamp_fim}: {seg.titulo_segmento}**{oradores_str}\n"
            f"  - {seg.resumo_bloco}{takeaways_str}"
        )
        capitulos.append(bloco_cap)

        resumo_blocos_texto_lista.append(
            f"- Bloco [{seg.timestamp_inicio} - {seg.timestamp_fim}] {seg.titulo_segmento}{oradores_str}:\n"
            f"  {seg.resumo_bloco}"
        )
        takeaways_fallback.extend(seg.takeaways_bloco[:2])

    resumo_blocos_texto = "\n\n".join(resumo_blocos_texto_lista)

    prompt_sintese = f"""
És um assistente especializado em Gestão de Conhecimento Pessoal (PKM) e síntese técnica para o Obsidian.
Analisaste detalhadamente os {len(segmentos_analisados)} blocos de um evento/vídeo técnico longo do YouTube.
Agora, gera o Resumo Executivo Global coeso e os Principais Takeaways transversais de todo o evento.

METADADOS DO VÍDEO:
- Título do Vídeo: {dados_video.get('titulo')}
- Canal: {dados_video.get('canal')}
- Duração: {dados_video.get('duracao_segundos')} segundos

SÍNTESE DE CADA BLOCO DO EVENTO:
{resumo_blocos_texto}

INSTRUÇÕES:
1. Resumo Executivo: Redige uma síntese coesa, densa e clara de todo o evento em 2 a 4 parágrafos em português formal (PT-PT).
2. Takeaways Principais: Lista com os 5 a 10 ensinamentos práticos e estratégicos mais valiosos de todo o evento em português.
3. Título Sugerido: Mantém o título na língua original em que o vídeo é falado (em português se o vídeo for em português; em inglês se for em inglês), sem traduções desnecessárias e limpo de clickbait.

Responde estritamente de acordo com o esquema JSON fornecido.
"""
    assinatura_sintese = analyzer.cache.hash_texto(
        f"{dados_video.get('titulo')}|{dados_video.get('canal')}|{resumo_blocos_texto}"
    )
    chave_sintese = analyzer.cache.gerar_chave(
        etapa="sintese_global",
        identificador=analyzer._id_video_cache(dados_video),
        modelo=analyzer.model_name,
        assinatura_conteudo=assinatura_sintese,
    )

    sintese = analyzer.cache.obter(chave_sintese, SinteseGlobal, ignorar_leitura=forcar)
    if sintese is not None:
        print("    ⚡ Cache hit na síntese global do vídeo longo.", flush=True)
        titulo_sugerido = str(
            sintese.titulo_sugerido or dados_video.get("titulo") or "Vídeo sem título"
        )
        resumo_executivo = sintese.resumo_executivo
        takeaways_principais = sintese.takeaways_principais
    else:
        config_obj = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=SinteseGlobal,
            temperature=0.2,
        )

        try:
            resp_sintese = analyzer._chamar_com_fallback(analyzer.model_name, [prompt_sintese], config_obj)
            if not resp_sintese or not resp_sintese.parsed:
                raise ValueError("O Gemini devolveu uma resposta nula ou inválida na síntese global do vídeo longo.")
            sintese = resp_sintese.parsed
            analyzer.cache.guardar(
                chave_sintese,
                sintese,
                meta={"etapa": "sintese_global", "modelo": analyzer.model_name},
            )
            titulo_sugerido = str(
                sintese.titulo_sugerido or dados_video.get("titulo") or "Vídeo sem título"
            )
            resumo_executivo = sintese.resumo_executivo
            takeaways_principais = sintese.takeaways_principais
        except Exception as e_sintese:
            print(
                f"    ⚠️ Síntese global falhou ({e_sintese}). A gerar consolidação local a partir dos blocos...",
                flush=True,
            )
            titulo_sugerido = str(dados_video.get("titulo") or "Vídeo sem título")
            resumo_executivo = "\n\n".join(seg.resumo_bloco for seg in segmentos_analisados if seg.resumo_bloco)
            takeaways_principais = (
                desduplicar_strings_fn(takeaways_fallback)[:10]
                if desduplicar_strings_fn
                else takeaways_fallback[:10]
            )

            sintese_fallback = SinteseGlobal(
                titulo_sugerido=titulo_sugerido,
                resumo_executivo=resumo_executivo,
                takeaways_principais=takeaways_principais,
            )
            analyzer.cache.guardar(
                chave_sintese,
                sintese_fallback,
                meta={
                    "etapa": "sintese_global",
                    "modelo": "fallback_local",
                    "degradado": True,
                },
            )
            try:
                estado_atual = analyzer.estado_pipeline.carregar(dados_video)
                analyzer.estado_pipeline.guardar(dados_video, estado_atual, degradado=True)
            except Exception:
                pass

    if criar_canonicalizer_fn is None:
        from analyzer import _criar_canonicalizer as criar_canonicalizer_fn
    if desduplicar_strings_fn is None:
        from analyzer import desduplicar_strings as desduplicar_strings_fn
    if desduplicar_videos_citados_fn is None:
        from analyzer import _desduplicar_videos_citados as desduplicar_videos_citados_fn

    canon = criar_canonicalizer_fn(analyzer.vault_path)
    pessoas_canon = canon.canonicalizar_pessoas(todas_pessoas)
    artefactos_canon = canon.canonicalizar_artefactos(todos_artefactos)
    obras_canon = canon.canonicalizar_obras(todas_obras)
    organizacoes_canon = canon.canonicalizar_strings("organizacao", todas_orgs)
    temas_canon = canon.canonicalizar_strings("tema", todos_temas)
    canon.gravar()

    return AnaliseVideo(
        titulo_sugerido=titulo_sugerido,
        resumo_executivo=resumo_executivo,
        takeaways_principais=takeaways_principais,
        metricas_e_numeros=desduplicar_strings_fn(todas_metricas),
        tensoes_e_riscos=desduplicar_strings_fn(todas_tensoes),
        agenda_e_previsoes=desduplicar_strings_fn(todas_agendas),
        recursos_e_links=desduplicar_strings_fn(todos_recursos),
        videos_citados=desduplicar_videos_citados_fn(todos_videos_citados),
        capitulos=capitulos,
        temas=temas_canon,
        pessoas=pessoas_canon,
        obras=obras_canon,
        organizacoes=organizacoes_canon,
        artefactos=artefactos_canon,
    )


def analisar_video_longo(
    analyzer: Any,
    dados_video: Dict[str, Any],
    forcar: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
    pausa_entre_blocos: Optional[float] = None,
) -> AnaliseVideo:
    """Processa um vídeo longo dividindo-o em blocos (texto ou áudio) e consolidando no final."""
    blocos = dados_video.get("transcricao_blocos") or []
    capitulos_originais = dados_video.get("capitulos_originais") or []
    caminho_audio = dados_video.get("caminho_audio")

    segmentos = []
    usar_audio = False

    if blocos:
        segmentos = analyzer._fatiar_transcricao(blocos, capitulos_originais)
    elif caminho_audio and os.path.exists(caminho_audio):
        from extrator import YouTubeExtractor

        print("    ✂️ A fatiar áudio longo com ffmpeg para processamento Map-Reduce...")
        segmentos = YouTubeExtractor().fatiar_audio(caminho_audio)
        usar_audio = True

    if not segmentos:
        raise ValueError("Não há transcrição nem áudio válido para fatiar o vídeo longo.")

    duracao_min = (dados_video.get("duracao_segundos") or 0) // 60
    modo_str = "áudio" if usar_audio else "texto"
    print(f"    🧩 Vídeo longo ({duracao_min} min). A ativar pipeline Map-Reduce ({modo_str}) em {len(segmentos)} blocos...")

    pausa_efetiva = max(
        0.0,
        float(
            pausa_entre_blocos
            if pausa_entre_blocos is not None
            else getattr(config, "PAUSA_ENTRE_BLOCOS_SEGUNDOS", 15.0)
        ),
    )

    segmentos_analisados = []
    try:
        for i, seg in enumerate(segmentos, 1):
            print(f"       -> [{i:02d}/{len(segmentos):02d}] A analisar bloco: {seg['ts_inicio']} a {seg['ts_fim']}...")
            analise_bloco = analyzer._analisar_segmento(dados_video, seg, i, len(segmentos), forcar=forcar)
            segmentos_analisados.append(analise_bloco)
            try:
                estado_atual = analyzer.estado_pipeline.carregar(dados_video)
                analyzer.estado_pipeline.guardar(
                    dados_video,
                    estado_atual,
                    passo_concluido=f"bloco_{i}_de_{len(segmentos)}",
                    proximo_passo="consolidar" if i == len(segmentos) else f"bloco_{i + 1}_de_{len(segmentos)}",
                )
            except Exception:
                pass
            if i < len(segmentos) and pausa_efetiva > 0:
                print(
                    f"       ⏳ Pausa de {pausa_efetiva:.0f}s antes do bloco {i + 1}/{len(segmentos)}...",
                    flush=True,
                )
                sleep_fn(pausa_efetiva)
    except Exception as e_bloco:
        if isinstance(e_bloco, QuotaExhaustedError):
            e_bloco.contexto = "segmento"
            e_bloco.indice = len(segmentos_analisados) + 1
            e_bloco.total = len(segmentos)
        try:
            estado_atual = analyzer.estado_pipeline.carregar(dados_video)
            analyzer.estado_pipeline.guardar(
                dados_video,
                estado_atual,
                erro=f"Falha no bloco {len(segmentos_analisados) + 1}/{len(segmentos)}: {str(e_bloco)}",
            )
        except Exception:
            pass
        raise
    finally:
        for seg in segmentos:
            chunk_path = seg.get("caminho_audio_chunk")
            if chunk_path and os.path.exists(chunk_path):
                try:
                    os.remove(chunk_path)
                except Exception:
                    pass

    print("    🔄 A consolidar entidades e a sintetizar o resumo executivo global...")
    return analyzer._consolidar_segmentos(dados_video, segmentos_analisados, forcar=forcar)
