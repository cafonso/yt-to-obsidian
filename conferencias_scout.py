"""Scout de conferências e análise/escrita de palestras individuais."""

from __future__ import annotations

import time
from typing import Any, Callable, Dict, Optional

import config
from canonicalizer import Canonicalizer
from extrator import formatar_tempo
from llm_cliente import QuotaExhaustedError
from models import AgendaScout, PalestraAnalise, SessaoScout

try:
    from google.genai import types as _genai_types
except ImportError:  # pragma: no cover
    _genai_types = None

types: Any = _genai_types


def preparar_contexto_scout(dados_video: Dict[str, Any]) -> str:
    """Prepara o material para o Scout: capítulos oficiais ou transcrição compactada em janelas de 30s."""
    capitulos = dados_video.get("capitulos_originais") or []
    if len(capitulos) >= 3:
        linhas_cap = [
            f"- {formatar_tempo(c.get('start_time', 0))} a {formatar_tempo(c.get('end_time', 0))}: {c.get('title', '')}"
            for c in capitulos
        ]
        return "CAPÍTULOS DETETADOS NOS METADADOS DO YOUTUBE:\n" + "\n".join(linhas_cap)

    blocos = dados_video.get("transcricao_blocos") or []
    if not blocos:
        transcricao = dados_video.get("transcricao")
        if not transcricao:
            raise ValueError("Não há capítulos nem transcrição disponíveis para executar o Scout.")
        return f"TRANSCRIÇÃO COMPLETA:\n{transcricao}"

    linhas_compactadas = []
    buffer_texto = []
    ts_janela = None

    for b in blocos:
        if ts_janela is None:
            ts_janela = b["start"]
        buffer_texto.append(b["text"])

        if (b["start"] - ts_janela) >= 30:
            linhas_compactadas.append(f"{formatar_tempo(ts_janela)} {' '.join(buffer_texto)}")
            buffer_texto = []
            ts_janela = None

    if buffer_texto and ts_janela is not None:
        linhas_compactadas.append(f"{formatar_tempo(ts_janela)} {' '.join(buffer_texto)}")

    return "TRANSCRIÇÃO COMPACTADA (JANELAS DE 30s):\n" + "\n".join(linhas_compactadas)


def executar_scout(analyzer: Any, dados_video: Dict[str, Any], forcar: bool = False) -> AgendaScout:
    """Executa 'The Scout' para mapear a agenda real de uma conferência ou vídeo longo."""
    contexto_scout = analyzer._preparar_contexto_scout(dados_video)
    assinatura = analyzer.cache.hash_texto(
        f"{contexto_scout}|{dados_video.get('titulo')}|"
        f"{config.MODELO_SCOUT}|{analyzer.fallback_model}"
    )

    chave = analyzer.cache.gerar_chave(
        etapa="scout",
        identificador=analyzer._id_video_cache(dados_video),
        modelo=config.MODELO_SCOUT,
        assinatura_conteudo=assinatura,
    )
    cached = analyzer.cache.obter(chave, AgendaScout, ignorar_leitura=forcar)
    if cached is not None:
        print("    ⚡ Cache hit no Scout (agenda já mapeada).", flush=True)
        return cached

    prompt = f"""
És um assistente especializado em conferências de tecnologia e estruturação de eventos técnicos.
Estás a analisar os metadados e o conteúdo de uma transmissão longa do YouTube ({dados_video.get('duracao_segundos')} segundos).

VÍDEO:
- Título Oficial: {dados_video.get('titulo')}
- Canal: {dados_video.get('canal')}
- Duração: {dados_video.get('duracao_segundos')} segundos
- Descrição do Vídeo:
{dados_video.get('descricao', '')[:3000]}

{contexto_scout}

OBJETIVO DO SCOUT:
1. Determina se este vídeo é uma conferência / evento com múltiplas palestras e oradores (eh_conferencia=True), ou se é um monólogo/conversa com uma única pessoa (eh_conferencia=False).
2. Se for uma conferência, extrai o nome curto e padronizado da conferência (ex: 'AIE CODE 2026', 'AI Engineer Summit 2026') e o Dia se mencionado no título ou descrição (ex: dia=2, dia_rotulo='Dia 2', data_sessao='2026-11-12').
3. Identifica todas as palestras/apresentações individuais que compõem este evento:
   - Timestamp e segundo de início (para deep link do YouTube).
   - Timestamp e segundo de fim.
   - Nome completo canónico do orador (se for apresentação individual).
   - Empresa ou organização do orador (ex: OpenAI, Anthropic, Warp, Cognition).
   - Título descritivo ou tema da palestra na língua original.
   - Classifica o tipo de sessão (palestra, keynote, painel, entrevista). Ignora intervalos vazios ou pausas de almoço.

Responde estritamente de acordo com o esquema JSON fornecido.
"""
    config_obj = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=AgendaScout,
        temperature=0.1,
    )

    resp = analyzer._chamar_com_fallback(config.MODELO_SCOUT, [prompt], config_obj)

    if not resp or not resp.parsed:
        raise ValueError("Falha ao executar o Scout sobre o vídeo.")

    resultado: AgendaScout = resp.parsed

    if resultado.eh_conferencia is None:
        raise ValueError("O Scout devolveu uma resposta sem o campo 'eh_conferencia'.")

    analyzer.cache.guardar(
        chave,
        resultado,
        meta={
            "etapa": "scout",
            "modelo": config.MODELO_SCOUT,
            "eh_conferencia": resultado.eh_conferencia,
        },
    )
    return resultado


def analisar_palestra(
    analyzer: Any,
    agenda: AgendaScout,
    sessao: SessaoScout,
    texto_palestra: str,
    canon: Canonicalizer,
    forcar: bool = False,
) -> PalestraAnalise:
    """Extrai detalhadamente os pontos e entidades de uma palestra individual da conferência."""
    identificador = (
        f"{agenda.nome_conferencia}|{sessao.segundos_inicio}|{sessao.segundos_fim}|{sessao.ordem}"
    )
    assinatura_texto = analyzer.cache.hash_texto(texto_palestra)
    chave_cache = analyzer.cache.gerar_chave(
        etapa="analisar_palestra",
        identificador=identificador,
        modelo=analyzer.model_name,
        assinatura_conteudo=assinatura_texto,
    )

    palestra = analyzer.cache.obter(
        chave_cache,
        PalestraAnalise,
        ignorar_leitura=forcar,
    )

    if palestra is None:
        orador_info = f"{sessao.orador_principal}" if sessao.orador_principal else "Vários / Painel"
        if sessao.organizacao:
            orador_info += f" ({sessao.organizacao})"

        prompt = f"""
És um assistente especializado em Gestão de Conhecimento Pessoal (PKM) e síntese técnica para o Obsidian.
Estás a analisar uma PALESTRA INDIVIDUAL ({sessao.ordem}/{len(agenda.sessoes)}) dentro da conferência '{agenda.nome_conferencia}' ({agenda.dia_rotulo or 'Dia 1'}).

CONTEXTO DA PALESTRA:
- Conferência: {agenda.nome_conferencia}
- Orador: {orador_info}
- Título da Palestra: {sessao.titulo_palestra}
- Intervalo Temporal: {sessao.timestamp_inicio} a {sessao.timestamp_fim}

TRANSCRIÇÃO DESTA PALESTRA:
{texto_palestra}

INSTRUÇÕES DE EXTRAÇÃO:
0. REGRA ESTRITA DE IDIOMAS E NOMES:
- TÍTULOS: Mantém o título da palestra na língua original (inglês).
  - NOMES DE PESSOAS: Apenas pessoas com NOME COMPLETO canónico (ex: 'Jason Liu', 'Zach Lloyd'). NUNCA apenas primeiro nome.
  - NOMES DE ARTEFACTOS: Mantém o nome oficial original (ex: 'GPT-4o', 'Claude 3.5 Sonnet', 'ArtCraft', 'Warp', 'LoRA').
  - RESUMO E TAKEAWAYS: Redige em português claro, formal e correto (PT-PT).

1. Título da Palestra: Título oficial ou descritivo da apresentação na língua original.
2. Resumo Executivo: 2 a 3 parágrafos densos e claros em português (PT-PT) sobre o conteúdo central debatido por este orador.
3. Takeaways Principais: 3 a 6 ensinamentos essenciais desta palestra.
4. Métricas & Números: Todos os dados quantitativos, percentagens, custos ou benchmarks citados nesta palestra.
5. Tensões & Riscos: Dificuldades técnicas, limitações ou mitos desmontados nesta palestra.
6. Agenda & Previsões: Prazos, anúncios futuros ou datas mencionadas nesta sessão.
7. Recursos & Links: Papers, repositórios GitHub ou ferramentas mencionadas.
8. Pessoas: Pessoas relevantes citadas com NOME COMPLETO canónico.
9. Obras: Livros, artigos ou papers citados com títulos originais e autores.
10. Organizações: Empresas ou instituições chave referidas nesta palestra.
11. Artefactos: Modelos, ferramentas, frameworks, agentes, hardware ou técnicas citados nesta palestra (com os 8 subtipos e fabricante).
12. Vídeos Citados: Vídeos explicitamente referenciados nesta palestra (com título original sem traduzir, canal/orador se mencionado e url_ou_id apenas se explícito; nunca inventar).  # novo

Responde estritamente de acordo com o esquema JSON fornecido.
"""
        config_obj = types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=PalestraAnalise,
            temperature=0.2,
        )

        try:
            resp = analyzer._chamar_com_fallback(analyzer.model_name, [prompt], config_obj)
        except QuotaExhaustedError as e_quota:
            e_quota.contexto = "segmento"
            e_quota.indice = sessao.ordem
            e_quota.total = len(agenda.sessoes)
            raise

        if not resp or not resp.parsed:
            raise ValueError(f"Falha ao analisar a palestra #{sessao.ordem}: {sessao.titulo_palestra}")

        palestra = resp.parsed
        analyzer.cache.guardar(
            chave_cache,
            palestra,
            meta={
                "etapa": "analisar_palestra",
                "conferencia": agenda.nome_conferencia,
                "segundos_inicio": sessao.segundos_inicio,
                "segundos_fim": sessao.segundos_fim,
                "ordem": sessao.ordem,
            },
            ignorar_escrita=forcar,
        )

    palestra.pessoas = canon.canonicalizar_pessoas(palestra.pessoas)
    palestra.artefactos = canon.canonicalizar_artefactos(palestra.artefactos)
    palestra.obras = canon.canonicalizar_obras(palestra.obras)
    palestra.organizacoes = canon.canonicalizar_strings("organizacao", palestra.organizacoes)
    palestra.temas = canon.canonicalizar_strings("tema", palestra.temas)

    return palestra


def processar_conferencia_completa(
    analyzer: Any,
    dados_video: Dict[str, Any],
    agenda: AgendaScout,
    writer: Any,
    data_leitura: Optional[str] = None,
    forcar: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
    criar_canonicalizer_fn: Optional[Callable[[Optional[str]], Canonicalizer]] = None,
) -> str:
    """Processa todas as palestras detetadas pelo Scout e gera as notas atómicas + MOC."""
    blocos = dados_video.get("transcricao_blocos") or []
    if not blocos:
        raise ValueError(
            "Não é possível processar conferência sem transcrição de texto. "
            "O modo conferência requer legendas do YouTube."
        )

    dia_rotulo = agenda.dia_rotulo or f"Dia {agenda.dia or 1}"
    total = len(agenda.sessoes)

    print(f"\n🏛️ A processar Conferência: '{agenda.nome_conferencia}' ({dia_rotulo})")
    print(f"📁 Pasta de destino: Videos/{agenda.nome_conferencia}/")
    print(f"📋 Total de palestras a extrair: {total}\n")

    if criar_canonicalizer_fn is None:
        from analyzer import _criar_canonicalizer as criar_canonicalizer_fn

    canon = criar_canonicalizer_fn(analyzer.vault_path)
    palestras_processadas = []

    for idx, sessao in enumerate(agenda.sessoes, 1):
        orador_str = sessao.orador_principal or "Painel"
        print(f"   -> [{idx:02d}/{total:02d}] {sessao.timestamp_inicio} {orador_str}: {sessao.titulo_palestra[:45]}...")

        blocos_fatia = [b for b in blocos if sessao.segundos_inicio <= b["start"] <= sessao.segundos_fim]
        if not blocos_fatia:
            blocos_fatia = [
                b for b in blocos if (sessao.segundos_inicio - 30) <= b["start"] <= (sessao.segundos_fim + 30)
            ]

        texto_fatia = "\n".join([f"{formatar_tempo(b['start'])} {b['text']}" for b in blocos_fatia])
        if not texto_fatia.strip():
            print(f"      ⚠️ Aviso: Transcrição vazia para a sessão #{sessao.ordem}. A avançar...")
            continue

        analise_palestra = analyzer.analisar_palestra(agenda, sessao, texto_fatia, canon)

        caminho_nota = writer.salvar_palestra_conferencia(dados_video, agenda, sessao, analise_palestra, data_leitura)
        palestras_processadas.append({
            "sessao": sessao,
            "caminho": caminho_nota,
            "analise": analise_palestra,
        })

        sleep_fn(1)

    canon.gravar()

    print("\n   📑 A compilar/atualizar o Índice MOC da conferência...")
    caminho_moc = writer.salvar_ou_atualizar_moc_conferencia(dados_video, agenda, palestras_processadas, data_leitura)
    print(f"   ✓ MOC da Conferência: {caminho_moc}")

    return str(caminho_moc)
