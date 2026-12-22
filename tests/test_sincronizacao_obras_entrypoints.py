from __future__ import annotations

import runpy
import sys
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace

import main
from sincronizacao_obras_estado import (
    descrever_ultima_sincronizacao,
    registar_ultima_sincronizacao,
    resolver_caminho_estado_sincronizacao,
)
from vault.actualizar_fichas_obras import (
    ResultadoReconciliacaoObras,
    ResultadoSincronizacaoObras,
    executar_sincronizacao_obras_padrao,
    formatar_resumo_sincronizacao_obras,
)


def test_resolver_caminho_estado_e_descricao(tmp_path: Path):
    padrao = resolver_caminho_estado_sincronizacao(pasta_cache=tmp_path)
    assert padrao == tmp_path / "ultima_sincronizacao_obras.json"
    assert descrever_ultima_sincronizacao(padrao, fallback_dias=7) == "primeira execução (fallback 7d)"

    explicit = tmp_path / "custom.json"
    assert resolver_caminho_estado_sincronizacao(explicit, pasta_cache=tmp_path) == explicit

    registar_ultima_sincronizacao(explicit, datetime(2026, 12, 10, 14, 30, tzinfo=timezone.utc))
    assert descrever_ultima_sincronizacao(explicit) == "2026-12-10 14:30 UTC"


def test_executar_sincronizacao_obras_padrao_e_resumo(tmp_path: Path, monkeypatch):
    capturado: dict[str, object] = {}

    def _fake_sync(**kwargs):
        capturado.update(kwargs)
        return ResultadoSincronizacaoObras(
            reconciliacao=ResultadoReconciliacaoObras(
                total_fichas=10,
                atualizadas=2,
                sem_alteracoes=8,
                matches_calibre=2,
                matches_zotero=1,
                dry_run=kwargs["dry_run"],
                fichas_alteradas=["Livro A.md", "Livro B.md"],
            ),
            novas_criadas=1,
            novas_calibre=1,
            novas_zotero=0,
            dry_run=kwargs["dry_run"],
            fichas_criadas=["Livro Novo.md"],
        )

    monkeypatch.setattr("vault.actualizar_fichas_obras.sincronizar_obras_catalogos", _fake_sync)

    class _FakeCore:
        catalogo_zotero = "zot"

        def _obter_catalogo_calibre(self):
            return "cal"

    estado = tmp_path / "estado.json"
    res, caminho = executar_sincronizacao_obras_padrao(_FakeCore(), caminho_estado=estado)

    assert caminho == estado
    assert capturado["catalogo_calibre"] == "cal"
    assert capturado["catalogo_zotero"] == "zot"
    assert capturado["criar_novas_recentes"] is True
    assert capturado["fallback_dias"] == 7
    assert capturado["dry_run"] is False

    resumo = formatar_resumo_sincronizacao_obras(res, caminho, incluir_ficheiros=True)
    assert "Reconciliadas: 2/10 (Calibre: 2, Zotero: 1) | Novas: 1 (Calibre: 1, Zotero: 0)" in resumo
    assert "Estado: atualizado" in resumo
    assert "Alteradas (2): Livro A.md, Livro B.md" in resumo
    assert "Criadas (1): Livro Novo.md" in resumo

    res_dry, caminho_dry = executar_sincronizacao_obras_padrao(
        _FakeCore(), caminho_estado=estado, dry_run=True
    )
    resumo_dry = formatar_resumo_sincronizacao_obras(res_dry, caminho_dry, incluir_ficheiros=True)
    assert "A alterar: 2/10 (Calibre: 2, Zotero: 1) | A criar: 1 (Calibre: 1, Zotero: 0)" in resumo_dry
    assert "Estado: dry-run (nenhum ficheiro alterado ou criado)" in resumo_dry
    assert "Seriam alteradas (2): Livro A.md, Livro B.md" in resumo_dry
    assert "Seriam criadas (1): Livro Novo.md" in resumo_dry


def test_cli_sincronizar_obras_flags(monkeypatch, tmp_path: Path, capsys):
    chamadas: list[dict] = []

    monkeypatch.setattr(main, "_resolver_cofre", lambda _v: tmp_path)
    monkeypatch.setattr(main, "configurar_logging", lambda _v: main.logger)
    monkeypatch.setattr(main, "_resolver_biblioteca_calibre", lambda _c: None)
    monkeypatch.setattr(main, "_criar_cache_local", lambda *a, **k: object())
    monkeypatch.setattr(main, "YouTubeExtractor", lambda: object())
    monkeypatch.setattr(main, "VideoAnalyzer", lambda **k: object())
    monkeypatch.setattr(main, "_resolver_catalogo_zotero", lambda: None)
    monkeypatch.setattr(main, "ObsidianVaultWriter", lambda *a, **k: object())

    def _fake_exec(writer, **kwargs):
        chamadas.append(kwargs)
        res = ResultadoSincronizacaoObras(
            reconciliacao=ResultadoReconciliacaoObras(total_fichas=4, atualizadas=1, matches_calibre=1),
            novas_criadas=0,
            dry_run=kwargs["dry_run"],
        )
        return res, Path(kwargs["caminho_estado"])

    monkeypatch.setattr(main, "executar_sincronizacao_obras_padrao", _fake_exec)
    estado = tmp_path / "sync.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "main.py",
            "--sincronizar-obras",
            "--dry-run",
            "--sem-novas",
            "--fallback-dias",
            "14",
            "--estado",
            str(estado),
        ],
    )

    main.main()
    out = capsys.readouterr().out

    assert len(chamadas) == 1
    assert chamadas[0]["dry_run"] is True
    assert chamadas[0]["criar_novas_recentes"] is False
    assert chamadas[0]["fallback_dias"] == 14
    assert chamadas[0]["caminho_estado"] == str(estado)
    assert "A alterar: 1/4" in out
    assert "Estado: dry-run (nenhum ficheiro alterado ou criado)" in out


def test_menu_interativo_opcao_10_sincroniza_e_cancela(monkeypatch, tmp_path: Path, capsys):
    for attr in ("YouTubeExtractor", "VideoAnalyzer", "ObsidianVaultWriter"):
        monkeypatch.setattr(main, attr, lambda *a, **k: object())
    monkeypatch.setattr(main, "_criar_cache_local", lambda *a, **k: object())
    monkeypatch.setattr(main, "_resolver_catalogo_zotero", lambda: None)

    estado = tmp_path / "estado_menu.json"
    monkeypatch.setattr(main, "resolver_caminho_estado_sincronizacao", lambda *a, **k: estado)

    execucoes: list[Path] = []

    def _fake_exec(writer, **kwargs):
        execucoes.append(Path(kwargs["caminho_estado"]))
        return (
            ResultadoSincronizacaoObras(
                reconciliacao=ResultadoReconciliacaoObras(total_fichas=3, atualizadas=1),
                novas_criadas=1,
                novas_zotero=1,
                dry_run=False,
                fichas_criadas=["Artigo X.md"],
            ),
            estado,
        )

    monkeypatch.setattr(main, "executar_sincronizacao_obras_padrao", _fake_exec)

    entradas = iter(["10", "n", "10", "", "0"])
    monkeypatch.setattr("builtins.input", lambda _="": next(entradas))

    main.menu_interativo(vault_path=str(tmp_path))
    out = capsys.readouterr().out

    assert len(execucoes) == 1
    assert "Sincronização cancelada." in out
    assert "Reconciliadas: 1/3" in out
    assert "Criadas (1): Artigo X.md" in out


def test_app_streamlit_sincronizar_obras_compacto(monkeypatch, tmp_path: Path):
    calls: list[tuple[str, object]] = []
    st_mod = ModuleType("streamlit")
    st_mod.set_page_config = lambda **kw: None
    st_mod.header = lambda msg: None
    st_mod.subheader = lambda msg: None
    st_mod.title = lambda msg: None
    st_mod.caption = lambda msg: calls.append(("caption", msg))
    st_mod.divider = lambda: None
    st_mod.metric = lambda label, value: calls.append(("metric", (label, value)))
    st_mod.dataframe = lambda data, **kw: calls.append(("dataframe", data))
    st_mod.markdown = lambda md: None
    st_mod.rerun = lambda: None
    st_mod.sidebar = nullcontext()
    st_mod.tabs = lambda labels: [nullcontext() for _ in labels]
    st_mod.columns = lambda spec: [
        nullcontext() for _ in (range(spec) if isinstance(spec, int) else spec)
    ]
    st_mod.expander = lambda label, **kw: (calls.append(("expander", (label, kw.get("expanded")))) or nullcontext())
    st_mod.text_input = lambda label, value="", **kw: str(tmp_path) if "Vault" in label else value
    st_mod.date_input = lambda label, value=None, **kw: value
    st_mod.number_input = lambda label, value=0, **kw: value
    st_mod.selectbox = lambda label, options, index=0, **kw: options[index]
    st_mod.checkbox = lambda label, value=False, **kw: value
    st_mod.text_area = lambda label, value="", **kw: ""
    st_mod.button = lambda label, **kw: "Sincronizar obras" in label
    st_mod.progress = lambda *a, **k: SimpleNamespace(progress=lambda *x, **y: None)
    st_mod.empty = lambda: SimpleNamespace(code=lambda *a, **k: None, info=lambda m: None, success=lambda m: None, warning=lambda m: None)
    st_mod.success = lambda msg: calls.append(("success", msg))
    st_mod.info = lambda msg: calls.append(("info", msg))
    st_mod.warning = lambda msg: None
    st_mod.error = lambda msg: None

    monkeypatch.setitem(sys.modules, "streamlit", st_mod)
    monkeypatch.setattr("main._resolver_catalogo_zotero", lambda: None)
    monkeypatch.setattr("vault_writer.ObsidianVaultWriter", lambda *a, **k: object())

    estado = tmp_path / "ultima_sincronizacao_obras.json"
    monkeypatch.setattr(
        "sincronizacao_obras_estado.resolver_caminho_estado_sincronizacao",
        lambda *a, **k: estado,
    )
    monkeypatch.setattr(
        "vault.actualizar_fichas_obras.executar_sincronizacao_obras_padrao",
        lambda *a, **k: (
            ResultadoSincronizacaoObras(
                reconciliacao=ResultadoReconciliacaoObras(
                    total_fichas=5,
                    atualizadas=1,
                    matches_calibre=1,
                    matches_zotero=2,
                    dry_run=False,
                    fichas_alteradas=["Obra 1.md"],
                ),
                novas_criadas=1,
                novas_calibre=1,
                dry_run=False,
                fichas_criadas=["Obra Nova.md"],
            ),
            estado,
        ),
    )

    runpy.run_path(str(Path(__file__).resolve().parent.parent / "app.py"), run_name="__main__")

    assert any(k == "expander" and v[0] == "Opções de sincronização" and v[1] is True for k, v in calls)
    assert any(k == "success" and "Reconciliadas: 1/5" in v for k, v in calls)
    assert ("metric", ("Reconciliadas", "1/5")) in calls
    assert ("metric", ("Novas criadas", 1)) in calls
    assert ("metric", ("Calibre", 1)) in calls
    assert ("metric", ("Zotero", 2)) in calls
    assert any(k == "expander" and v[0] == "Detalhes de fichas alteradas e criadas" and v[1] is True for k, v in calls)
    assert any(k == "dataframe" and len(v) == 2 for k, v in calls)
