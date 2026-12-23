from pathlib import Path
from types import SimpleNamespace
import sys
import types

import pytest

import config
from analyzer import VideoAnalyzer
from extrator import YouTubeExtractor, _normalizar_idioma_whisper
from llm_cliente import chamar_openai_compativel, conteudos_tem_anexo_nao_textual


class _FakeTranscriptions:
    def __init__(self, respostas):
        self._respostas = list(respostas)
        self.chamadas = []

    def create(self, **kwargs):
        self.chamadas.append(kwargs)
        return self._respostas.pop(0)


class _FakeGroqClient:
    def __init__(self, transcriptions):
        self.audio = SimpleNamespace(transcriptions=transcriptions)


def _injetar_groq_falso(monkeypatch, transcriptions):
    fake_mod = types.ModuleType("groq")
    fake_mod.Groq = lambda api_key=None: _FakeGroqClient(transcriptions)
    monkeypatch.setitem(sys.modules, "groq", fake_mod)
    monkeypatch.setattr(config, "GROQ_ATIVO", True)
    monkeypatch.setattr(config, "GROQ_API_KEY", "gsk_test")
    monkeypatch.setattr("utils.registar_chamada_groq", lambda *_a, **_kw: None)


def test_normalizar_idioma_whisper():
    assert _normalizar_idioma_whisper("pt-BR") == "pt"
    assert _normalizar_idioma_whisper("en-US") == "en"
    assert _normalizar_idioma_whisper("ES") == "es"
    assert _normalizar_idioma_whisper("") is None
    assert _normalizar_idioma_whisper(None) is None
    assert _normalizar_idioma_whisper("und") is None


def test_transcrever_com_groq_blocos_devolve_timestamps_e_omite_idioma_quando_none(
    monkeypatch, tmp_path
):
    audio = tmp_path / "sample.m4a"
    audio.write_bytes(b"fake-audio-bytes")

    resp = SimpleNamespace(
        text="Hello world. Second line.",
        segments=[
            {"start": 0.0, "end": 4.2, "text": "Hello world."},
            {"start": 65.0, "end": 70.5, "text": "Second line."},
        ],
    )
    transcriptions = _FakeTranscriptions([resp])
    _injetar_groq_falso(monkeypatch, transcriptions)

    extrator = YouTubeExtractor()
    texto, blocos = extrator.transcrever_com_groq_blocos(audio, idioma=None)

    assert len(transcriptions.chamadas) == 1
    chamada = transcriptions.chamadas[0]
    assert chamada["response_format"] == "verbose_json"
    assert "language" not in chamada

    assert len(blocos) == 2
    assert blocos[0] == {"start": 0.0, "duration": 4.2, "text": "Hello world."}
    assert blocos[1] == {"start": 65.0, "duration": 5.5, "text": "Second line."}
    assert "[00:00] Hello world." in texto
    assert "[01:05] Second line." in texto


def test_transcrever_com_groq_blocos_fatia_audio_grande_e_limpa_chunks(
    monkeypatch, tmp_path
):
    audio = tmp_path / "long.m4a"
    audio.write_bytes(b"0" * 500)

    chunk1 = tmp_path / "long_part_000.m4a"
    chunk2 = tmp_path / "long_part_001.m4a"
    chunk1.write_bytes(b"111")
    chunk2.write_bytes(b"222")

    resp1 = SimpleNamespace(
        text="Intro",
        segments=[{"start": 2.0, "end": 5.0, "text": "Intro"}],
    )
    resp2 = SimpleNamespace(
        text="Body",
        segments=[{"start": 3.0, "end": 8.0, "text": "Body"}],
    )
    transcriptions = _FakeTranscriptions([resp1, resp2])
    _injetar_groq_falso(monkeypatch, transcriptions)

    extrator = YouTubeExtractor()
    monkeypatch.setattr(
        extrator,
        "fatiar_audio",
        lambda _caminho, duracao_chunk=600: [
            {"caminho_audio_chunk": str(chunk1)},
            {"caminho_audio_chunk": str(chunk2)},
        ],
    )

    texto, blocos = extrator.transcrever_com_groq_blocos(
        audio,
        idioma="en-US",
        max_bytes_chunk=100,
        duracao_chunk_segundos=600,
    )

    assert len(transcriptions.chamadas) == 2
    assert transcriptions.chamadas[0]["language"] == "en"
    assert len(blocos) == 2
    assert blocos[0]["start"] == 2.0
    assert blocos[1]["start"] == 603.0
    assert "[10:03] Body" in texto
    assert not chunk1.exists()
    assert not chunk2.exists()


def test_extrair_tudo_passa_idioma_inferido_e_preenche_blocos_groq(
    monkeypatch, tmp_path
):
    audio_path = tmp_path / "temp_audio_dQw4w9WgXcQ.m4a"
    audio_path.write_bytes(b"abc")

    extrator = YouTubeExtractor()
    monkeypatch.setattr(
        extrator,
        "obter_metadados",
        lambda _url: {
            "id": "dQw4w9WgXcQ",
            "titulo": "English Talk",
            "canal": "Tech",
            "canal_id": "UC123",
            "canal_url": "https://youtube.com/@tech",
            "data": "2026-01-01",
            "duracao_segundos": 3600,
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "descricao": "",
            "capitulos_originais": [],
            "idioma": "en",
            "is_live": False,
            "live_status": "not_live",
        },
    )
    monkeypatch.setattr(extrator, "obter_transcricao_blocos", lambda _vid: None)
    monkeypatch.setattr(extrator, "descarregar_audio", lambda _url, _vid: str(audio_path))

    idiomas_recebidos = []

    def fake_whisper(caminho, idioma=None):
        idiomas_recebidos.append(idioma)
        return (
            "[00:05] Hello from Whisper",
            [{"start": 5.0, "duration": 3.0, "text": "Hello from Whisper"}],
        )

    monkeypatch.setattr(extrator, "transcrever_com_groq_blocos", fake_whisper)

    dados = extrator.extrair_tudo("https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    assert idiomas_recebidos == ["en"]
    assert dados["transcricao"] == "[00:05] Hello from Whisper"
    assert len(dados["transcricao_blocos"]) == 1
    assert dados["caminho_audio"] is None
    assert not audio_path.exists()


def test_descarregar_audio_usa_pasta_temporaria_fora_do_cwd(monkeypatch, tmp_path):
    monkeypatch.setattr("extrator._pasta_audio_temporario", lambda: tmp_path)

    opcoes_capturadas = {}

    class _FakeYDL:
        def __init__(self, opts):
            opcoes_capturadas.update(opts)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def download(self, urls):
            Path(opcoes_capturadas["outtmpl"]).write_bytes(b"ok")

    monkeypatch.setattr("extrator.yt_dlp.YoutubeDL", _FakeYDL)

    caminho = YouTubeExtractor().descarregar_audio(
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"
    )
    assert Path(caminho).parent == tmp_path
    assert Path(caminho).name == "temp_audio_dQw4w9WgXcQ.m4a"


def test_chamar_openai_compativel_rejeita_anexo_multimodal():
    anexo_audio = SimpleNamespace(name="files/audio123")
    assert conteudos_tem_anexo_nao_textual(["prompt", anexo_audio]) is True
    assert conteudos_tem_anexo_nao_textual(["prompt"]) is False

    with pytest.raises(ValueError, match="não suporta anexos multimodais"):
        chamar_openai_compativel(
            client=object(),
            nome_provedor="Groq",
            modelo="m",
            modelo_default="m",
            conteudos=["prompt", anexo_audio],
            config_obj=SimpleNamespace(response_schema=object()),
        )


def test_fallback_salta_groq_e_dit_quando_ha_anexo_audio():
    analyzer = VideoAnalyzer.__new__(VideoAnalyzer)
    analyzer.fallback_model = "gemini-lite"
    analyzer.groq_client = object()
    analyzer.dit_client = object()

    chamadas = []

    def fake_gemini(modelo, conteudos, config_obj):
        chamadas.append(modelo)
        raise RuntimeError(f"falha {modelo}")

    def fake_groq(modelo, conteudos, config_obj):
        chamadas.append("groq")
        return "nao_devia_correr"

    def fake_dit(modelo, conteudos, config_obj):
        chamadas.append("dit")
        return "nao_devia_correr"

    analyzer._chamar_gemini_com_retry = fake_gemini
    analyzer._chamar_groq = fake_groq
    analyzer._chamar_dit = fake_dit

    anexo_audio = SimpleNamespace(name="files/audio123")
    with pytest.raises(RuntimeError, match="Todos os fornecedores falharam"):
        analyzer._chamar_com_fallback("gemini-principal", ["prompt", anexo_audio], None)

    assert chamadas == ["gemini-principal", "gemini-lite"]
