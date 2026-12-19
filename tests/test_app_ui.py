#tests/test_app_ui.py
import datetime
import importlib
import sys
from contextlib import nullcontext
from types import ModuleType, SimpleNamespace


class _FakeStatusBox:
    def __init__(self, calls: list[tuple[str, str]]):
        self._calls = calls

    def info(self, msg: str):
        self._calls.append(("status.info", msg))

    def success(self, msg: str):
        self._calls.append(("status.success", msg))

    def warning(self, msg: str):
        self._calls.append(("status.warning", msg))


class _FakeBarra:
    def __init__(self, calls: list[tuple[str, object]]):
        self._calls = calls

    def progress(self, value, text: str = ""):
        self._calls.append(("barra.progress", (value, text)))


class _FakePlaceholder:
    def __init__(self, calls: list[tuple[str, str]], nome: str):
        self._calls = calls
        self._nome = nome

    def code(self, text: str, language: str = "text"):
        self._calls.append((f"{self._nome}.code", text))


def _construir_streamlit_fake(
    *,
    urls_texto: str,
    iniciar: bool,
    vault_path: str,
    calls: list[tuple[str, object]],
    status_box: _FakeStatusBox,
    barra: _FakeBarra,
):
    st_mod = ModuleType("streamlit")

    st_mod.set_page_config = lambda **kwargs: calls.append(("set_page_config", kwargs))
    st_mod.header = lambda msg: calls.append(("header", msg))
    st_mod.subheader = lambda msg: calls.append(("subheader", msg))
    st_mod.title = lambda msg: calls.append(("title", msg))
    st_mod.caption = lambda msg: calls.append(("caption", msg))
    st_mod.divider = lambda: calls.append(("divider", None))
    st_mod.metric = lambda label, value: calls.append(("metric", (label, value)))
    st_mod.dataframe = lambda data, **kwargs: calls.append(("dataframe", data))
    st_mod.markdown = lambda md: calls.append(("markdown", md))
    st_mod.rerun = lambda: calls.append(("rerun", None))

    st_mod.sidebar = nullcontext()
    st_mod.tabs = lambda labels: [nullcontext() for _ in labels]
    st_mod.columns = lambda spec: [
        nullcontext() for _ in (range(spec) if isinstance(spec, int) else spec)
    ]
    st_mod.expander = lambda label, **kwargs: nullcontext()

    st_mod.text_input = lambda label, value="", **kwargs: (
        vault_path if "Vault" in label else value
    )
    st_mod.date_input = lambda label, value=None, **kwargs: (
        value or datetime.date(2026, 11, 29)
    )
    st_mod.number_input = lambda label, value=0, **kwargs: value
    st_mod.selectbox = lambda label, options, index=0, **kwargs: options[index]
    st_mod.checkbox = lambda label, value=False, **kwargs: value
    st_mod.text_area = lambda label, value="", **kwargs: urls_texto
    st_mod.button = lambda label, **kwargs: iniciar if "Iniciar Extração" in label else False

    st_mod.progress = lambda value, text="": (
        calls.append(("progress.init", (value, text))) or barra
    )
    st_mod.empty = lambda: status_box

    st_mod.success = lambda msg: calls.append(("st.success", msg))
    st_mod.info = lambda msg: calls.append(("st.info", msg))
    st_mod.warning = lambda msg: calls.append(("st.warning", msg))
    st_mod.error = lambda msg: calls.append(("st.error", msg))

    return st_mod


def _carregar_app_com_fakes(
    monkeypatch,
    tmp_path,
    *,
    urls_texto: str,
    iniciar: bool = True,
    processar_fn,
    estados_por_id: dict[str, SimpleNamespace] | None = None,
    historico_inicial: dict | None = None,
):
    calls: list[tuple[str, object]] = []
    status_box = _FakeStatusBox(calls)
    barra = _FakeBarra(calls)
    estados = estados_por_id or {}
    hist_path = tmp_path / "historico_processados.json"

    import json

    hist_path.write_text(
        json.dumps(historico_inicial or {}, ensure_ascii=False),
        encoding="utf-8",
    )

    st_fake = _construir_streamlit_fake(
        urls_texto=urls_texto,
        iniciar=iniciar,
        vault_path=str(tmp_path),
        calls=calls,
        status_box=status_box,
        barra=barra,
    )
    monkeypatch.setitem(sys.modules, "streamlit", st_fake)

    class _FakeExtractor:
        pass

    class _FakeEstadoPipeline:
        def carregar(self, payload):
            return estados.get(payload.get("id"))

    class _FakeAnalyzer:
        def __init__(self, vault_path=None, cache=None):
            self.estado_pipeline = _FakeEstadoPipeline()

    class _FakeWriter:
        def __init__(self, vault_path, validar_links=True, biblioteca_calibre=None):
            self.biblioteca_calibre = biblioteca_calibre

    monkeypatch.setattr("extrator.YouTubeExtractor", _FakeExtractor)
    monkeypatch.setattr("analyzer.VideoAnalyzer", _FakeAnalyzer)
    monkeypatch.setattr("vault_writer.ObsidianVaultWriter", _FakeWriter)
    monkeypatch.setattr("servicos.resolver_caminho_historico", lambda _vp=None: hist_path)
    monkeypatch.setattr("servicos.processar_um_video", processar_fn)

    if "app" in sys.modules:
        mod = importlib.reload(sys.modules["app"])
    else:
        mod = importlib.import_module("app")

    return mod, calls

def test_app_ui_sucesso_limpo_exibe_resumo_em_success(monkeypatch, tmp_path):
    url = "https://www.youtube.com/watch?v=psLc-46GqY0"

    def _fake_processar(**kwargs):
        return True

    _, calls = _carregar_app_com_fakes(
        monkeypatch,
        tmp_path,
        urls_texto=url,
        processar_fn=_fake_processar,
        estados_por_id={"psLc-46GqY0": SimpleNamespace(degradado=False)},
    )

    status_success = [msg for kind, msg in calls if kind == "status.success"]
    infos = [msg for kind, msg in calls if kind == "st.info"]

    assert len(status_success) == 1
    assert "1/1 vídeo integrado no Obsidian" in status_success[0]
    assert "**1** novo integrado, **0** já existiam (ignorados), **0** com falha" in status_success[0]
    assert not any("ignorado" in msg or "degradado" in msg for msg in infos)
    assert not any(kind == "st.error" for kind, _ in calls)


def test_app_ui_sucesso_multiplos_videos_concordancia_plural(monkeypatch, tmp_path):
    urls = (
        "https://www.youtube.com/watch?v=vid00000001\n"
        "https://www.youtube.com/watch?v=vid00000002"
    )

    def _fake_processar(**kwargs):
        return True

    _, calls = _carregar_app_com_fakes(
        monkeypatch,
        tmp_path,
        urls_texto=urls,
        processar_fn=_fake_processar,
        estados_por_id={
            "vid00000001": SimpleNamespace(degradado=False),
            "vid00000002": SimpleNamespace(degradado=False),
        },
    )

    status_success = [msg for kind, msg in calls if kind == "status.success"]
    assert len(status_success) == 1
    assert "2/2 vídeos integrados no Obsidian" in status_success[0]
    assert "**2** novos integrados, **0** já existiam (ignorados), **0** com falha" in status_success[0]


def test_app_ui_lote_misto_separa_info_e_error(monkeypatch, tmp_path):
    u_novo = "https://www.youtube.com/watch?v=vid00000001"
    u_ja = "https://www.youtube.com/watch?v=vid00000002"
    u_err = "https://www.youtube.com/watch?v=vid00000003"

    def _fake_processar(url, **kwargs):
        if "vid00000001" in url:
            return True
        return False

    _, calls = _carregar_app_com_fakes(
        monkeypatch,
        tmp_path,
        urls_texto="\n".join([u_novo, u_ja, u_err]),
        processar_fn=_fake_processar,
        historico_inicial={"vid00000002": {"titulo": "Já existia"}},
        estados_por_id={
            "vid00000001": SimpleNamespace(degradado=False),
            "vid00000003": SimpleNamespace(erro_ultimo_passo="Falha simulada"),
        },
    )

    status_warnings = [msg for kind, msg in calls if kind == "status.warning"]
    infos = [msg for kind, msg in calls if kind == "st.info"]
    errors = [msg for kind, msg in calls if kind == "st.error"]

    assert len(status_warnings) == 1
    assert "**1** novo integrado, **1** já existia (ignorado), **1** com falha" in status_warnings[0]
    assert any("vid00000002" in msg and "ignorado" in msg for msg in infos)
    assert any("vid00000003" in msg and "Falha simulada" in msg for msg in errors)

def test_app_ui_sem_urls_validos_emite_warning(monkeypatch, tmp_path):
    chamou_processar = False

    def _fake_processar(**kwargs):
        nonlocal chamou_processar
        chamou_processar = True
        return False

    _, calls = _carregar_app_com_fakes(
        monkeypatch,
        tmp_path,
        urls_texto="# apenas comentário\n   ",
        processar_fn=_fake_processar,
    )

    assert not chamou_processar
    assert ("st.warning", "Introduza pelo menos um URL do YouTube válido.") in calls


def test_app_ui_processar_colecao_chama_pipeline(monkeypatch, tmp_path):
    calls: list[tuple[str, object]] = []
    status_box = _FakeStatusBox(calls)
    barra = _FakeBarra(calls)
    recebido: dict[str, object] = {}

    st_fake = _construir_streamlit_fake(
        urls_texto="",
        iniciar=False,
        vault_path=str(tmp_path),
        calls=calls,
        status_box=status_box,
        barra=barra,
    )
    st_fake.text_input = lambda label, value="", **kwargs: (
        str(tmp_path)
        if "Vault" in label
        else "https://www.youtube.com/playlist?list=PL123456"
        if "playlist" in label.lower()
        else value
    )
    st_fake.button = lambda label, **kwargs: "Processar Coleção" in label

    import servicos as servicos_mod

    monkeypatch.setitem(sys.modules, "streamlit", st_fake)
    monkeypatch.setattr(servicos_mod, "processar_um_video", lambda **kwargs: False)

    def _fake_processar_colecao(url, extrator, analyzer, writer, **kwargs):
        recebido["url"] = url
        recebido.update(kwargs)
        return tmp_path / "Videos" / "PL123456" / "PL123456.md"

    monkeypatch.setattr(servicos_mod, "processar_colecao", _fake_processar_colecao)

    import extrator as extrator_mod
    import analyzer as analyzer_mod
    import vault_writer as vw_mod

    monkeypatch.setattr(extrator_mod, "YouTubeExtractor", lambda: SimpleNamespace())
    monkeypatch.setattr(
        analyzer_mod,
        "VideoAnalyzer",
        lambda vault_path=None: SimpleNamespace(estado_pipeline=SimpleNamespace()),
    )
    monkeypatch.setattr(vw_mod, "ObsidianVaultWriter", lambda *a, **kw: SimpleNamespace())

    if "app" in sys.modules:
        del sys.modules["app"]
    importlib.import_module("app")

    assert recebido["url"] == "https://www.youtube.com/playlist?list=PL123456"
    assert recebido["tipo_colecao"] == "playlist"
    assert recebido["processar_videos"] is False
    status_success = [msg for kind, msg in calls if kind == "status.success"]
    assert any("MOC da coleção criado/atualizado em" in msg for msg in status_success)