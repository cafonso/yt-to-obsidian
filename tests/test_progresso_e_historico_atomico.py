import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from llm_cliente import executar_com_fallback
from servicos import carregar_historico, gravar_historico
from utils import capturar_progresso, emitir_progresso


def test_gravar_historico_atomico_grava_e_nao_deixa_temporarios(tmp_path: Path):
    destino = tmp_path / "historico_processados.json"
    dados = {"abc123def45": {"titulo": "Vídeo A", "canal": "Canal X"}}

    gravar_historico(dados, destino)

    assert destino.exists()
    assert carregar_historico(destino) == dados
    assert list(tmp_path.glob("*.tmp")) == []


def test_gravar_historico_preserva_anterior_se_replace_falhar(tmp_path: Path, monkeypatch):
    destino = tmp_path / "historico_processados.json"
    original = {"vid00000001": {"titulo": "Original"}}
    destino.write_text(json.dumps(original), encoding="utf-8")

    def fake_replace(_src, _dst):
        raise OSError("disco cheio simulado")

    monkeypatch.setattr("servicos.os.replace", fake_replace)

    gravar_historico({"vid00000002": {"titulo": "Novo"}}, destino)

    # Ficheiro original permanece intacto e o temporário é limpo
    assert carregar_historico(destino) == original
    assert list(tmp_path.glob("*.tmp")) == []


def test_capturar_progresso_desacopla_de_stdout_e_grava_no_ficheiro_log(
    tmp_path: Path, capsys
):
    log_file = tmp_path / "teste.log"
    logger = logging.getLogger("yt_obsidian")
    file_handler = logging.FileHandler(log_file, mode="w", encoding="utf-8")
    logger.addHandler(file_handler)
    nivel_anterior = logger.level
    logger.setLevel(logging.INFO)

    recebidas: list[str] = []
    try:
        with capturar_progresso(recebidas.append):
            emitir_progresso("Passo 1 concluído")
            emitir_progresso("Aviso importante", nivel=logging.WARNING)

        out = capsys.readouterr().out
        assert out == ""
        assert recebidas == ["Passo 1 concluído", "Aviso importante"]

        # Fora do contexto volta a emitir para stdout
        emitir_progresso("Linha CLI")
        assert "Linha CLI" in capsys.readouterr().out
    finally:
        logger.removeHandler(file_handler)
        file_handler.close()
        logger.setLevel(nivel_anterior)

    conteudo_log = log_file.read_text(encoding="utf-8")
    assert "Passo 1 concluído" in conteudo_log
    assert "Aviso importante" in conteudo_log


def test_llm_cliente_emite_progresso_via_callback_sem_poluir_stdout(capsys):
    mensagens: list[str] = []

    with capturar_progresso(mensagens.append):
        resultado = executar_com_fallback(
            [
                ("Gemini", lambda _m: (_ for _ in ()).throw(RuntimeError("429")), "g-main"),
                ("Groq", lambda _m: "ok_groq", "groq-m"),
            ]
        )

    assert resultado == "ok_groq"
    assert capsys.readouterr().out == ""
    assert any("A tentar Gemini" in m for m in mensagens)
    assert any("Gemini falhou" in m for m in mensagens)
    assert any("A tentar Groq" in m for m in mensagens)


def test_streamlit_log_stream_buffering_por_linha(monkeypatch):
    import sys
    from contextlib import nullcontext

    # Importa apenas a classe StreamlitLogStream com stub mínimo se ainda não carregada
    renders: list[str] = []
    placeholder = SimpleNamespace(code=lambda txt, language="text": renders.append(txt))

    if "app" in sys.modules:
        cls = sys.modules["app"].StreamlitLogStream
    else:
        import app as app_mod
        cls = app_mod.StreamlitLogStream

    stream = cls(placeholder, max_linhas=3)
    stream.write("parte 1 ")
    assert renders == []  # não re-renderiza antes de completar a linha
    stream.write("parte 2\n")
    assert len(renders) == 1
    assert renders[-1] == "parte 1 parte 2"

    stream.registar("linha 2")
    stream.registar("linha 3")
    stream.registar("linha 4")
    assert len(renders) == 4
    assert renders[-1] == "linha 2\nlinha 3\nlinha 4"
