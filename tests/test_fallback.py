import pytest
from analyzer import VideoAnalyzer


def _criar_analyzer_sem_init(fallback_model: str | None) -> VideoAnalyzer:
    analyzer = VideoAnalyzer.__new__(VideoAnalyzer)
    analyzer.fallback_model = fallback_model
    return analyzer


def test_chamar_com_fallback_usa_fallback_quando_principal_falha():
    analyzer = _criar_analyzer_sem_init("gemini-fallback")
    chamadas = []

    def fake_retry(modelo, conteudos, config_obj):
        chamadas.append(modelo)
        if modelo == "gemini-principal":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        return "resposta_ok"

    analyzer._chamar_gemini_com_retry = fake_retry

    resultado = analyzer._chamar_com_fallback("gemini-principal", ["prompt"], None)

    assert resultado == "resposta_ok"
    assert chamadas == ["gemini-principal", "gemini-fallback"]


def test_chamar_com_fallback_preserva_erros_de_todos_os_fornecedores():
    analyzer = _criar_analyzer_sem_init("gemini-fallback")

    # Força a existência dos clientes para que entrem no ciclo
    analyzer.groq_client = object()
    analyzer.dit_client = object()

    def fake_gemini(modelo, conteudos, config_obj):
        if modelo == "gemini-principal":
            raise RuntimeError("429 quota excedida")
        raise ValueError("404 modelo invalido")

    def fake_groq(modelo, conteudos, config_obj):
        raise RuntimeError("Groq rate limit")

    def fake_dit(modelo, conteudos, config_obj):
        raise RuntimeError("DIT timeout")

    analyzer._chamar_gemini_com_retry = fake_gemini
    analyzer._chamar_groq = fake_groq
    analyzer._chamar_dit = fake_dit

    with pytest.raises(RuntimeError) as exc_info:
        analyzer._chamar_com_fallback("gemini-principal", ["prompt"], None)

    mensagem = str(exc_info.value)
    assert "Todos os fornecedores falharam" in mensagem
    assert "429 quota excedida" in mensagem
    assert "404 modelo invalido" in mensagem
    assert "Groq rate limit" in mensagem
    assert "DIT timeout" in mensagem


def test_chamar_com_fallback_propaga_erro_original_sem_fallback():
    analyzer = _criar_analyzer_sem_init(None)

    def fake_retry(modelo, conteudos, config_obj):
        raise ValueError("erro original")

    analyzer._chamar_gemini_com_retry = fake_retry

    with pytest.raises(ValueError, match="erro original"):
        analyzer._chamar_com_fallback("gemini-principal", ["prompt"], None)


def test_chamar_com_fallback_quando_so_existe_principal_e_falha():
    """Quando não há fallbacks configurados, o erro do único fornecedor é propagado
    tal-e-qual (sem embrulhar em RuntimeError agregado)."""
    analyzer = _criar_analyzer_sem_init(None)

    analyzer.groq_client = None
    analyzer.dit_client = None

    def fake_retry(modelo, conteudos, config_obj):
        raise ValueError("erro original")

    analyzer._chamar_gemini_com_retry = fake_retry

    with pytest.raises(ValueError, match="erro original") as exc_info:
        analyzer._chamar_com_fallback("gemini-principal", ["prompt"], None)

    mensagem = str(exc_info.value)
    assert "erro original" in mensagem
    assert "Todos os fornecedores falharam" not in mensagem
    assert "Groq" not in mensagem
    assert "DIT" not in mensagem