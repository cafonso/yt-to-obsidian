# tests/test_groq.py
import os

import pytest

from analyzer import VideoAnalyzer
from models import AnaliseVideo
from google.genai import types


@pytest.mark.skipif(
    not os.getenv("GROQ_API_KEY"),
    reason="GROQ_API_KEY não definida — teste de integração Groq saltado",
)




def test_chamar_groq_retorna_analise_valida():
    """Testa a chamada direta ao Groq com schema Pydantic (AnaliseVideo)."""
    analyzer = VideoAnalyzer()
    assert analyzer.groq_client is not None, "Cliente Groq não foi inicializado"

    prompt = """
Analisa este texto curto e devolve uma análise estruturada.

TEXTO:
O GPT-4o da OpenAI é um modelo multimodal. Andrej Karpathy mencionou o livro "Deep Learning" de Goodfellow.
"""

    config_obj = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=AnaliseVideo,
        temperature=0.2,
    )

    resposta = analyzer._chamar_groq(
        modelo=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        conteudos=[prompt],
        config_obj=config_obj,
    )

    analise = resposta.parsed
    assert isinstance(analise, AnaliseVideo)
    assert analise.resumo_executivo
    assert analise.titulo_sugerido
    # Pelo menos uma entidade deve ter sido extraída
    assert analise.pessoas or analise.obras or analise.artefactos