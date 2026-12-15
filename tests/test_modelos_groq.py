# tests/test_modelos_groq.py
import os
import pytest
from groq import Groq
from dotenv import load_dotenv

load_dotenv()

def test_listar_modelos_groq():
    """Lista os modelos disponíveis na conta Groq (texto + áudio).
    
    Não falha se não houver chave — apenas informa.
    """
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        pytest.skip("GROQ_API_KEY não definida")

    client = Groq(api_key=api_key)

    print("\nA consultar modelos disponíveis...\n")
    modelos = client.models.list()

    texto = []
    audio = []
    outros = []

    for m in modelos.data:
        mid = m.id
        if "whisper" in mid.lower():
            audio.append(mid)
        elif any(x in mid.lower() for x in [
            "llama", "mixtral", "gemma", "qwen",
            "gpt-oss", "muse", "deepseek"
        ]):
            texto.append(mid)
        else:
            outros.append(mid)

    print("=== MODELOS DE TEXTO (úteis para análise) ===")
    for m in sorted(texto):
        print(f"  • {m}")

    print("\n=== MODELOS DE ÁUDIO (Whisper) ===")
    if audio:
        for m in sorted(audio):
            print(f"  • {m}")
    else:
        print("  (nenhum modelo Whisper encontrado)")

    if outros:
        print("\n=== OUTROS ===")
        for m in sorted(outros):
            print(f"  • {m}")

    print(f"\nTotal: {len(modelos.data)} modelos")

    # O teste passa desde que a chamada à API tenha funcionado
    assert len(modelos.data) > 0