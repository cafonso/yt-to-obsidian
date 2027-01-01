from analyzer import _eh_erro_transitorio

import pytest

from analyzer import QuotaExhaustedError, VideoAnalyzer
from models import AgendaScout, SegmentoAnalise, SessaoScout

class _DeadlineExceededFake(Exception):
    pass


def test_erro_transitorio_cobre_codigos_e_deadline():
    assert _eh_erro_transitorio(RuntimeError("500 INTERNAL")) is True
    assert _eh_erro_transitorio(RuntimeError("503 UNAVAILABLE")) is True
    assert _eh_erro_transitorio(_DeadlineExceededFake("504 Deadline Exceeded")) is True
    assert _eh_erro_transitorio(RuntimeError("429 RESOURCE_EXHAUSTED")) is False


def test_quota_diaria_bloqueia_retry_e_erro_400_nao_e_transitorio():
    assert _eh_erro_transitorio(RuntimeError("429 RESOURCE_EXHAUSTED"), quota_diaria=True) is False
    assert _eh_erro_transitorio(RuntimeError("503 UNAVAILABLE"), quota_diaria=True) is False
    assert _eh_erro_transitorio(ValueError("400 INVALID_ARGUMENT"), quota_diaria=False) is False
    

def _criar_analyzer_minimo(tmp_path, monkeypatch):
    monkeypatch.setattr("analyzer.genai.Client", lambda *a, **kw: object())
    return VideoAnalyzer(
        model_name="gemini-2.5-flash-lite",
        vault_path=tmp_path / "vault",
    )


def test_video_longo_quota_esgotada_marca_contexto_segmento_e_indices(tmp_path, monkeypatch):
    analyzer = _criar_analyzer_minimo(tmp_path, monkeypatch)

    blocos = [
        {"start": 0, "duration": 60, "text": "parte 1"},
        {"start": 60, "duration": 60, "text": "parte 2"},
        {"start": 120, "duration": 60, "text": "parte 3"},
    ]
    segmentos = [
        {"ts_inicio": "00:00", "ts_fim": "01:00", "texto": "parte 1"},
        {"ts_inicio": "01:00", "ts_fim": "02:00", "texto": "parte 2"},
        {"ts_inicio": "02:00", "ts_fim": "03:00", "texto": "parte 3"},
    ]

    monkeypatch.setattr(analyzer, "_fatiar_transcricao", lambda *a, **kw: segmentos)
    monkeypatch.setattr("analyzer.time.sleep", lambda *a, **kw: None)

    def _analisar_seg_fake(dados_video, seg, idx, total, forcar=False):
        if idx == 2:
            raise QuotaExhaustedError("429 RESOURCE_EXHAUSTED")
        return SegmentoAnalise(
            timestamp_inicio=seg["ts_inicio"],
            timestamp_fim=seg["ts_fim"],
            titulo_segmento=f"Bloco {idx}",
            resumo_bloco="Resumo ok.",
        )

    monkeypatch.setattr(analyzer, "_analisar_segmento", _analisar_seg_fake)

    dados_video = {
        "id": "vid_longo_429",
        "titulo": "Vídeo Longo Teste",
        "duracao_segundos": 7200,
        "transcricao_blocos": blocos,
    }

    with pytest.raises(QuotaExhaustedError) as exc_info:
        analyzer.analisar_video_longo(dados_video)

    assert exc_info.value.contexto == "segmento"
    assert exc_info.value.indice == 2
    assert exc_info.value.total == 3


def test_analisar_palestra_quota_esgotada_marca_contexto_segmento_e_ordem(tmp_path, monkeypatch):
    analyzer = _criar_analyzer_minimo(tmp_path, monkeypatch)

    agenda = AgendaScout(
        eh_conferencia=True,
        nome_conferencia="Conf Teste 2026",
        dia=1,
        dia_rotulo="Dia 1",
        sessoes=[
            SessaoScout(
                ordem=1,
                timestamp_inicio="00:00",
                timestamp_fim="20:00",
                segundos_inicio=0,
                segundos_fim=1200,
                titulo_palestra="Talk 1",
                orador_principal="Ana Silva",
            ),
            SessaoScout(
                ordem=2,
                timestamp_inicio="20:00",
                timestamp_fim="40:00",
                segundos_inicio=1200,
                segundos_fim=2400,
                titulo_palestra="Talk 2",
                orador_principal="Bruno Costa",
            ),
        ],
    )

    def _falhar_quota(*a, **kw):
        raise QuotaExhaustedError("429 RESOURCE_EXHAUSTED")

    monkeypatch.setattr(analyzer, "_chamar_com_fallback", _falhar_quota)

    class _CanonDummy:
        def canonicalizar_pessoas(self, x):
            return x

        def canonicalizar_artefactos(self, x):
            return x

        def canonicalizar_obras(self, x):
            return x

        def canonicalizar_strings(self, _tipo, x):
            return x

    with pytest.raises(QuotaExhaustedError) as exc_info:
        analyzer.analisar_palestra(
            agenda=agenda,
            sessao=agenda.sessoes[1],
            texto_palestra="00:10 texto da palestra",
            canon=_CanonDummy(),
        )

    assert exc_info.value.contexto == "segmento"
    assert exc_info.value.indice == 2
    assert exc_info.value.total == 2


def test_chamar_gemini_com_retry_faz_backoff_em_429_temporario():
    from types import SimpleNamespace
    from llm_cliente import chamar_gemini_com_retry

    chamadas = 0
    esperas: list[float] = []

    def _generate_content(**_kwargs):
        nonlocal chamadas
        chamadas += 1
        if chamadas == 1:
            raise RuntimeError("429 RESOURCE_EXHAUSTED: Please retry in 24.5s.")
        return SimpleNamespace(parsed={"ok": True})

    fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=_generate_content))

    resp = chamar_gemini_com_retry(
        fake_client,
        "gemini-teste",
        ["prompt"],
        None,
        max_tentativas=3,
        sleep_fn=esperas.append,
    )

    assert resp.parsed == {"ok": True}
    assert chamadas == 2
    assert esperas == [24.5]


def test_chamar_gemini_com_retry_aborta_imediatamente_em_quota_diaria():
    from types import SimpleNamespace
    from llm_cliente import chamar_gemini_com_retry

    esperas: list[float] = []

    def _generate_content(**_kwargs):
        raise RuntimeError(
            "429 RESOURCE_EXHAUSTED: Quota exceeded for metric GenerateRequestsPerDayPerProjectPerModel"
        )

    fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=_generate_content))

    with pytest.raises(QuotaExhaustedError):
        chamar_gemini_com_retry(
            fake_client,
            "gemini-teste",
            ["prompt"],
            None,
            max_tentativas=3,
            sleep_fn=esperas.append,
        )

    assert esperas == []


def test_chamar_gemini_com_retry_esgota_tentativas_em_429_persistente():
    from types import SimpleNamespace
    from llm_cliente import chamar_gemini_com_retry

    esperas: list[float] = []

    def _generate_content(**_kwargs):
        raise RuntimeError('429 RESOURCE_EXHAUSTED {"retryDelay": "12s"}')

    fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=_generate_content))

    with pytest.raises(QuotaExhaustedError):
        chamar_gemini_com_retry(
            fake_client,
            "gemini-teste",
            ["prompt"],
            None,
            max_tentativas=3,
            sleep_fn=esperas.append,
        )

    assert esperas == [12.0, 12.0]