"""Estado partilhado e utilitários comuns da interface Streamlit."""

from __future__ import annotations

import datetime
import inspect
import io
import os
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import streamlit as st

import config
import servicos
from vault_writer import ObsidianVaultWriter

if TYPE_CHECKING:
    from zotero_catalogo import CatalogoZotero

OPCAO_CALIBRE_OUTRO = "Outro caminho..."
OPCAO_ZOTERO_OUTRO = "Outro caminho..."
OPCAO_ZOTERO_DESATIVADO = "Desativado"

MODOS_CONFERENCIA: dict[str, str | None] = {
    "Automático": None,
    "Conferência": "split",
    "Nota única": "unico",
}


def _normalizar_caminho_zotero_ui(caminho: str | Path) -> Path:
    p = Path(str(caminho).strip())
    if p.is_file() and p.name.casefold() == "zotero.sqlite":
        return p.parent
    return p


@st.cache_resource(show_spinner=False)
def _carregar_catalogo_zotero_cached(caminho_str: str | None) -> CatalogoZotero | None:
    if caminho_str is None:
        return servicos.resolver_catalogo_zotero()
    try:
        return servicos.resolver_catalogo_zotero(caminho_str)
    except TypeError:
        return servicos.resolver_catalogo_zotero()


def obter_catalogo_zotero_app() -> CatalogoZotero | None:
    inicializar_estado_app()
    opcoes = opcoes_zotero_labels()
    escolha = st.session_state.get("cfg_zotero_escolha", opcoes[0])
    if escolha == OPCAO_ZOTERO_DESATIVADO:
        return None
    bib = obter_biblioteca_zotero()
    if bib is None:
        if escolha == OPCAO_ZOTERO_OUTRO:
            return None
        return _carregar_catalogo_zotero_cached(None)
    padrao = getattr(config, "BIBLIOTECA_ZOTERO_PADRAO", None)
    if (
        escolha != OPCAO_ZOTERO_OUTRO
        and padrao is not None
        and bib.caminho == padrao.caminho
    ):
        return _carregar_catalogo_zotero_cached(None)
    return _carregar_catalogo_zotero_cached(str(bib.caminho))


def limpar_cache_zotero_app() -> None:
    _carregar_catalogo_zotero_cached.clear()


def opcoes_calibre_labels() -> list[str]:
    opcoes = [
        f"{bib.nome} ({bib.caminho})"
        for bib in config.BIBLIOTECAS_CALIBRE_CONHECIDAS
    ]
    opcoes.append(OPCAO_CALIBRE_OUTRO)
    return opcoes


def opcoes_zotero_labels() -> list[str]:
    conhecidas = getattr(config, "BIBLIOTECAS_ZOTERO_CONHECIDAS", [])
    opcoes = [f"{bib.nome} ({bib.caminho})" for bib in conhecidas]
    if opcoes:
        opcoes.append(OPCAO_ZOTERO_OUTRO)
        opcoes.append(OPCAO_ZOTERO_DESATIVADO)
    else:
        opcoes.append(OPCAO_ZOTERO_DESATIVADO)
        opcoes.append(OPCAO_ZOTERO_OUTRO)
    return opcoes


def inicializar_estado_app() -> None:
    """Garante que todas as chaves de configuração partilhadas existem em `st.session_state`."""
    opcoes_zot = opcoes_zotero_labels()
    padrao_zot = getattr(config, "BIBLIOTECA_ZOTERO_PADRAO", None)
    escolha_zot_default = (
        OPCAO_ZOTERO_DESATIVADO
        if not getattr(config, "ZOTERO_ATIVADO", True)
        else opcoes_zot[0]
    )
    defaults: dict[str, Any] = {
        "cfg_vault_path": str(config.DEFAULT_VAULT_PATH),
        "cfg_calibre_escolha": opcoes_calibre_labels()[0],
        "cfg_calibre_custom_path": (
            str(config.BIBLIOTECA_CALIBRE_PADRAO.caminho)
            if config.BIBLIOTECA_CALIBRE_PADRAO
            else ""
        ),
        "cfg_zotero_escolha": escolha_zot_default,
        "cfg_zotero_custom_path": str(padrao_zot.caminho) if padrao_zot else "",
        "cfg_data_leitura": datetime.date.today(),
        "cfg_modo_conferencia_label": "Automático",
        "cfg_forcar": False,
        "cfg_validar_links": True,
        "cfg_profundidade_citacoes": config.PROFUNDIDADE_CITACOES_PADRAO,
    }
    for chave, valor in defaults.items():
        if chave not in st.session_state:
            st.session_state[chave] = valor


def obter_vault_path() -> str:
    inicializar_estado_app()
    return str(st.session_state["cfg_vault_path"])


def obter_data_leitura() -> datetime.date:
    inicializar_estado_app()
    val = st.session_state["cfg_data_leitura"]
    return val if isinstance(val, datetime.date) else datetime.date.today()


def obter_modo_conferencia() -> str | None:
    inicializar_estado_app()
    label = st.session_state.get("cfg_modo_conferencia_label", "Automático")
    return MODOS_CONFERENCIA.get(label, None)


def obter_biblioteca_calibre() -> config.BibliotecaCalibreConfig | None:
    inicializar_estado_app()
    opcoes = opcoes_calibre_labels()
    escolha = st.session_state.get("cfg_calibre_escolha", opcoes[0])
    if escolha == OPCAO_CALIBRE_OUTRO:
        caminho_custom = str(st.session_state.get("cfg_calibre_custom_path", "")).strip()
        if caminho_custom:
            caminho_cb = Path(caminho_custom)
            nome_cb = caminho_cb.name or str(caminho_cb)
            return config.BibliotecaCalibreConfig(
                nome=nome_cb,
                caminho=caminho_cb,
                url_nome=nome_cb,
            )
        return config.BIBLIOTECA_CALIBRE_PADRAO
    if escolha in opcoes:
        idx = opcoes.index(escolha)
        if idx < len(config.BIBLIOTECAS_CALIBRE_CONHECIDAS):
            return config.BIBLIOTECAS_CALIBRE_CONHECIDAS[idx]
    return config.BIBLIOTECA_CALIBRE_PADRAO


def obter_biblioteca_zotero() -> config.BibliotecaZoteroConfig | None:
    inicializar_estado_app()
    opcoes = opcoes_zotero_labels()
    escolha = st.session_state.get("cfg_zotero_escolha", opcoes[0])
    if escolha == OPCAO_ZOTERO_DESATIVADO:
        return None
    if escolha == OPCAO_ZOTERO_OUTRO:
        caminho_custom = str(st.session_state.get("cfg_zotero_custom_path", "")).strip()
        if caminho_custom:
            caminho_zt = _normalizar_caminho_zotero_ui(caminho_custom)
            nome_zt = caminho_zt.name or str(caminho_zt)
            return config.BibliotecaZoteroConfig(nome=nome_zt, caminho=caminho_zt)
        return None
    conhecidas = getattr(config, "BIBLIOTECAS_ZOTERO_CONHECIDAS", [])
    if escolha in opcoes:
        idx = opcoes.index(escolha)
        if idx < len(conhecidas):
            return conhecidas[idx]
    if not getattr(config, "ZOTERO_ATIVADO", True):
        return None
    return getattr(config, "BIBLIOTECA_ZOTERO_PADRAO", None)


def zotero_caminho_valido(caminho: str | Path) -> bool:
    """Verifica se o caminho aponta para uma pasta com `zotero.sqlite` ou para o próprio ficheiro."""
    texto = str(caminho).strip()
    if not texto:
        return False
    pasta = _normalizar_caminho_zotero_ui(texto)
    return (pasta / "zotero.sqlite").is_file()


def resolver_caminho_nota_historico(
    nota_raw: str | None,
    vault_path: str | Path,
) -> Path | None:
    """Resolve o caminho de uma nota registada no histórico face ao cofre atual."""
    texto = str(nota_raw or "").strip()
    if not texto or texto == "-":
        return None
    caminho = Path(texto)
    if caminho.is_absolute():
        return caminho
    return Path(vault_path) / caminho


def construir_uri_obsidian(caminho_nota: Path) -> str:
    """Constrói o URI `obsidian://open?path=...` para abrir a nota diretamente no Obsidian."""
    caminho_abs = str(caminho_nota.resolve())
    return f"obsidian://open?path={quote(caminho_abs, safe='')}"


def abrir_nota_no_obsidian(caminho_nota: Path | None) -> tuple[bool, str]:
    """Abre uma nota local no Obsidian via URI nativo do sistema operativo."""
    if caminho_nota is None:
        return False, "Este registo não tem caminho de nota associado."
    if not caminho_nota.is_file():
        return False, f"Ficheiro da nota não encontrado: {caminho_nota}"

    uri = construir_uri_obsidian(caminho_nota)
    try:
        startfile = getattr(os, "startfile", None)
        if callable(startfile):
            startfile(uri)
        else:
            webbrowser.open(uri)
    except OSError as exc:
        return False, f"Não foi possível abrir no Obsidian: {exc}"
    return True, f"A abrir no Obsidian: {caminho_nota.name}"


def criar_vault_writer_app(
    vault_path: str,
    *,
    validar_links: bool,
    biblioteca_calibre: object,
    catalogo_zotero: object | None,
) -> ObsidianVaultWriter:
    kwargs_writer: dict[str, Any] = {
        "validar_links": validar_links,
        "biblioteca_calibre": biblioteca_calibre,
    }
    if (
        catalogo_zotero is not None
        and "catalogo_zotero" in inspect.signature(ObsidianVaultWriter.__init__).parameters
    ):
        kwargs_writer["catalogo_zotero"] = catalogo_zotero
    return ObsidianVaultWriter(vault_path, **kwargs_writer)


def descrever_zotero(catalogo_zotero: object | None) -> tuple[bool, str]:
    if catalogo_zotero is None:
        return False, "Desativado ou indisponível"
    total_itens = getattr(catalogo_zotero, "total_itens", None)
    if total_itens is None:
        entradas = getattr(catalogo_zotero, "entradas", None) or getattr(
            catalogo_zotero, "itens", None
        )
        total_itens = len(entradas) if entradas is not None else None
    if total_itens is not None:
        return True, f"Ativo ({total_itens} itens)"
    return True, "Ativo"


def cofre_valido(vault_path: str | Path) -> bool:
    """Verifica se o caminho do cofre Obsidian aponta para uma pasta existente."""
    texto = str(vault_path).strip()
    if not texto:
        return False
    p = Path(texto)
    return p.exists() and p.is_dir()


def validar_cofre_ou_erro(vault_path: str | Path) -> bool:
    """Valida o cofre e apresenta uma mensagem de erro clara na UI se for inválido."""
    if cofre_valido(vault_path):
        return True
    st.error(
        f"Cofre Obsidian não encontrado: `{vault_path}`. Verifique o caminho em **Configuração**.",
        icon=":material/error:",
    )
    return False


def descrever_opcoes_nao_padrao() -> list[str]:
    """Devolve etiquetas curtas para opções globais alteradas face aos valores por omissão."""
    inicializar_estado_app()
    ativas: list[str] = []
    modo = str(st.session_state.get("cfg_modo_conferencia_label", "Automático"))
    if modo != "Automático":
        ativas.append(f"Modo: {modo}")
    if bool(st.session_state.get("cfg_forcar", False)):
        ativas.append("Reprocessar existentes")
    if not bool(st.session_state.get("cfg_validar_links", True)):
        ativas.append("Sem validação de links")
    prof = int(st.session_state.get("cfg_profundidade_citacoes", config.PROFUNDIDADE_CITACOES_PADRAO))
    if prof != config.PROFUNDIDADE_CITACOES_PADRAO:
        ativas.append(f"Profundidade: {prof}")
    data_leitura = obter_data_leitura()
    if data_leitura != datetime.date.today():
        ativas.append(f"Diário: {data_leitura.isoformat()}")
    return ativas


def render_resumo_cofre(*, mostrar_opcoes_processamento: bool = False) -> None:
    """Mostra uma linha discreta com o cofre ativo e eventuais opções não-padrão."""
    vault_str = obter_vault_path()
    vault = Path(vault_str)
    calibre = obter_biblioteca_calibre()
    nome_calibre = calibre.nome if calibre else "desativado"
    zotero = obter_biblioteca_zotero()
    nome_zotero = zotero.nome if zotero else "desativado"
    st.caption(f"Cofre: `{vault.name or vault}` · Calibre: `{nome_calibre}` · Zotero: `{nome_zotero}`")

    if not cofre_valido(vault_str):
        st.warning(
            f"O cofre configurado (`{vault_str}`) não existe. Ajuste o caminho em **Configuração**.",
            icon=":material/warning:",
        )

    if mostrar_opcoes_processamento:
        opcoes_ativas = descrever_opcoes_nao_padrao()
        if opcoes_ativas:
            with st.container(horizontal=True):
                for etiqueta in opcoes_ativas:
                    st.badge(etiqueta, icon=":material/tune:", color="orange")


class StreamlitLogStream(io.TextIOBase):
    """Recebe eventos de progresso (e fallback de stdout) e atualiza o painel por linha."""

    def __init__(self, placeholder: Any, max_linhas: int = 60):
        self.placeholder = placeholder
        self.max_linhas = max_linhas
        self.buffer = ""
        self._parcial = ""

    def _renderizar(self) -> None:
        linhas = self.buffer.splitlines()[-self.max_linhas:]
        self.placeholder.code("\n".join(linhas), language="text")

    def registar(self, mensagem: str) -> None:
        """Recebe uma mensagem completa via callback de progresso e renderiza uma única vez."""
        if not mensagem:
            return
        if self._parcial:
            self.buffer += self._parcial + "\n"
            self._parcial = ""
        self.buffer += mensagem.rstrip("\r\n") + "\n"
        self._renderizar()

    def write(self, text: str) -> int:
        if not text:
            return 0
        self._parcial += text
        if "\n" in self._parcial:
            partes = self._parcial.split("\n")
            self._parcial = partes.pop()
            self.buffer += "\n".join(partes) + "\n"
            self._renderizar()
        return len(text)

    def flush(self) -> None:
        if self._parcial:
            self.buffer += self._parcial + "\n"
            self._parcial = ""
            self._renderizar()
