from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Mapping, Optional

try:
    from dotenv import load_dotenv

    # Carrega .env ao lado deste ficheiro, antes de ler qualquer variável.
    load_dotenv(
        dotenv_path=Path(__file__).resolve().parent / ".env",
        override=False,
    )
except ImportError:
    pass


# Pastas organizadas dentro do cofre (nomes limpos e universais)
PASTA_VIDEOS = "Videos"
PASTA_PESSOAS = "Pessoas"
PASTA_LIVROS = "Livros"
PASTA_TEMAS = "Temas"
PASTA_ARTEFACTOS = "Artefactos"
PASTA_ORGANIZACOES = "Organizações"

# Subtipos válidos para artefactos (usado para normalização defensiva)
SUBTIPOS_ARTEFACTO = {
    "modelo", "framework", "ferramenta", "agente",
    "tecnica", "hardware", "plataforma", "dataset",
}

DECISOES_MAX_BYTES = 2 * 1024 * 1024
DECISOES_MAX_BACKUPS = 3


@dataclass(frozen=True)
class BibliotecaCalibreConfig:
    nome: str
    caminho: Path
    url_nome: str = ""


@dataclass(frozen=True)
class BibliotecaZoteroConfig:
    nome: str
    caminho: Path


def _parse_int(env: Mapping[str, str], chave: str, default: int, minimo: Optional[int] = None) -> int:
    bruto = env.get(chave)
    if bruto is None or str(bruto).strip() == "":
        valor = default
    else:
        try:
            valor = int(str(bruto).strip())
        except ValueError:
            valor = default
    return max(minimo, valor) if minimo is not None else valor


def _parse_float(
    env: Mapping[str, str],
    chave: str,
    default: float,
    minimo: Optional[float] = None,
) -> float:
    bruto = env.get(chave)
    if bruto is None or str(bruto).strip() == "":
        valor = default
    else:
        try:
            valor = float(str(bruto).strip())
        except ValueError:
            valor = default
    return max(minimo, valor) if minimo is not None else valor


def _parse_bool_1(env: Mapping[str, str], chave: str, default: str = "1") -> bool:
    return env.get(chave, default) == "1"


@dataclass(frozen=True)
class AppSettings:
    """Configuração centralizada e imutável da aplicação (instanciável por ambiente/cofre)."""

    vault_path: Path
    livro_registo: Path
    log_level: str

    modelo_gemini: str
    fallback_model: str
    modelo_scout: str

    groq_api_key: str
    groq_model: str
    groq_ativo: bool

    dit_api_key: str
    dit_model: str
    dit_ativo: bool

    limiar_video_longo_segundos: int
    duracao_chunk_segundos: int

    canon_dir: Path
    aliases_path: Path
    decisoes_path: Path
    revisao_path: Path
    canon_threshold_fusao_auto: int
    canon_threshold_revisao: int
    canon_blocking_por_ultimo_token: bool
    canon_aprender_aliases: bool
    canon_escrever_revisao: bool
    canon_escrever_decisoes: bool

    gemini_max_tentativas: int
    gemini_backoff_base_segundos: float
    gemini_backoff_teto_segundos: float
    gemini_backoff_jitter: float
    gemini_backoff_base_429: float
    gemini_backoff_base_503: float
    gemini_respeitar_retry_after: bool

    cache_ativo: bool
    cache_dir_name: str
    cache_versao: str

    biblioteca_calibre_padrao: Optional[BibliotecaCalibreConfig]
    bibliotecas_calibre_conhecidas: tuple[BibliotecaCalibreConfig, ...]
    pasta_cache_calibre_padrao: Path

    zotero_data_dir: Optional[Path]
    zotero_ativado: bool
    biblioteca_zotero_padrao: Optional[BibliotecaZoteroConfig]
    bibliotecas_zotero_conhecidas: tuple[BibliotecaZoteroConfig, ...]

    profundidade_citacoes_padrao: int
    pausa_entre_videos_fio_segundos: float
    pausa_entre_blocos_segundos: float

    def com_vault(self, novo_vault: str | Path) -> "AppSettings":
        """Devolve uma nova instância de configuração apontada para outro cofre Obsidian."""
        base = Path(novo_vault)
        canon_dir = base / self.canon_dir.name
        return replace(
            self,
            vault_path=base,
            livro_registo=base / "logs" / self.livro_registo.name,
            canon_dir=canon_dir,
            aliases_path=canon_dir / self.aliases_path.name,
            decisoes_path=canon_dir / self.decisoes_path.name,
            revisao_path=canon_dir / self.revisao_path.name,
        )

    def caminhos_canonicalizacao(self) -> tuple[Path, Path, Path]:
        """Devolve `(aliases_path, decisoes_path, revisao_path)` para o cofre desta instância."""
        return (self.aliases_path, self.decisoes_path, self.revisao_path)


def carregar_config(
    env: Optional[Mapping[str, str]] = None,
    vault_path: Optional[str | Path] = None,
) -> AppSettings:
    """Constrói um objeto `AppSettings` a partir do ambiente fornecido (por omissão `os.environ`)."""
    fonte = os.environ if env is None else env

    default_vault_str = str(vault_path) if vault_path is not None else fonte.get("OBSIDIAN_VAULT_PATH", "Obsidian Vault")
    cofre = Path(default_vault_str)

    canon_dir = Path(fonte.get("CANON_DIR", str(cofre / ".canonicalizacao")))
    aliases_path = Path(fonte.get("ALIASES_PATH", str(canon_dir / "aliases.yaml")))
    decisoes_path = Path(fonte.get("DECISOES_PATH", str(canon_dir / "decisoes.jsonl")))
    revisao_path = Path(fonte.get("REVISAO_PATH", str(canon_dir / "revisao.md")))

    groq_api_key = fonte.get("GROQ_API_KEY", "").strip()
    dit_api_key = fonte.get("DIT_API_KEY", "").strip()

    calibre_path_str = fonte.get("CALIBRE_LIBRARY_PATH", "").strip()
    bib_calibre = (
        BibliotecaCalibreConfig(
            nome="Principal",
            caminho=Path(calibre_path_str),
            url_nome=fonte.get("CALIBRE_LIBRARY_URL_NAME", ""),
        )
        if calibre_path_str
        else None
    )

    zotero_path_str = fonte.get("ZOTERO_DATA_DIR", "").strip()
    zotero_dir = Path(zotero_path_str) if zotero_path_str else None
    zotero_ativado = (
        fonte.get("ZOTERO_ATIVADO", "1").strip().lower() not in {"0", "false", "nao", "não"}
        and zotero_dir is not None
    )
    bib_zotero = (
        BibliotecaZoteroConfig(nome="Principal", caminho=zotero_dir)
        if zotero_dir is not None
        else None
    )

    return AppSettings(
        vault_path=cofre,
        livro_registo=cofre / "logs" / "yt_obsidian.log",
        log_level=fonte.get("LOG_LEVEL", "INFO"),
        modelo_gemini=fonte.get("GEMINI_MODEL", "gemini-3.6-flash"),
        fallback_model=fonte.get("FALLBACK_MODEL", "gemini-3.5-flash-lite"),
        modelo_scout=fonte.get("MODELO_SCOUT", "gemini-3.5-flash-lite"),
        groq_api_key=groq_api_key,
        groq_model=fonte.get("GROQ_MODEL", "openai/gpt-oss-120b"),
        groq_ativo=bool(groq_api_key),
        dit_api_key=dit_api_key,
        dit_model=fonte.get("DIT_MODEL", "google/gpt-6.2-astra"),
        dit_ativo=bool(dit_api_key),
        limiar_video_longo_segundos=_parse_int(fonte, "LIMIAR_VIDEO_LONGO", 45 * 60),
        duracao_chunk_segundos=_parse_int(fonte, "DURACAO_CHUNK", 30 * 60),
        canon_dir=canon_dir,
        aliases_path=aliases_path,
        decisoes_path=decisoes_path,
        revisao_path=revisao_path,
        canon_threshold_fusao_auto=_parse_int(fonte, "CANON_THRESHOLD_FUSAO_AUTO", 95),
        canon_threshold_revisao=_parse_int(fonte, "CANON_THRESHOLD_REVISAO", 85),
        canon_blocking_por_ultimo_token=_parse_bool_1(fonte, "CANON_BLOCKING_POR_ULTIMO_TOKEN", "1"),
        canon_aprender_aliases=_parse_bool_1(fonte, "CANON_APRENDER_ALIASES", "1"),
        canon_escrever_revisao=_parse_bool_1(fonte, "CANON_ESCREVER_REVISAO", "1"),
        canon_escrever_decisoes=_parse_bool_1(fonte, "CANON_ESCREVER_DECISOES", "1"),
        gemini_max_tentativas=_parse_int(fonte, "GEMINI_MAX_TENTATIVAS", 5),
        gemini_backoff_base_segundos=_parse_float(fonte, "GEMINI_BACKOFF_BASE", 5.0),
        gemini_backoff_teto_segundos=_parse_float(fonte, "GEMINI_BACKOFF_TETO", 120.0),
        gemini_backoff_jitter=_parse_float(fonte, "GEMINI_BACKOFF_JITTER", 0.2),
        gemini_backoff_base_429=_parse_float(fonte, "GEMINI_BACKOFF_BASE_429", 15.0),
        gemini_backoff_base_503=_parse_float(fonte, "GEMINI_BACKOFF_BASE_503", 5.0),
        gemini_respeitar_retry_after=_parse_bool_1(fonte, "GEMINI_RESPEITAR_RETRY_AFTER", "1"),
        cache_ativo=_parse_bool_1(fonte, "CACHE_ATIVO", "1"),
        cache_dir_name=fonte.get("CACHE_DIR_NAME", ".cache_llm"),
        cache_versao=fonte.get("CACHE_VERSAO", "v1"),
        biblioteca_calibre_padrao=bib_calibre,
        bibliotecas_calibre_conhecidas=(bib_calibre,) if bib_calibre else (),
        pasta_cache_calibre_padrao=Path(fonte.get("CALIBRE_CACHE_DIR", ".cache")),
        zotero_data_dir=zotero_dir,
        zotero_ativado=zotero_ativado,
        biblioteca_zotero_padrao=bib_zotero,
        bibliotecas_zotero_conhecidas=(bib_zotero,) if bib_zotero else (),
        profundidade_citacoes_padrao=_parse_int(fonte, "PROFUNDIDADE_CITACOES_PADRAO", 2, minimo=0),
        pausa_entre_videos_fio_segundos=_parse_float(
            fonte, "PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS", 120.0, minimo=0.0
        ),
        pausa_entre_blocos_segundos=_parse_float(
            fonte, "PAUSA_ENTRE_BLOCOS_SEGUNDOS", 15.0, minimo=0.0
        ),
    )


# ---------------------------------------------------------------------------
# Instância padrão e constantes de módulo (compatibilidade retroativa)
# ---------------------------------------------------------------------------
SETTINGS = carregar_config()

DEFAULT_VAULT_PATH = str(SETTINGS.vault_path)
COFRE_PADRAO = SETTINGS.vault_path
LIVRO_REGISTO = SETTINGS.livro_registo
LOG_LEVEL = SETTINGS.log_level

MODELO_GEMINI = SETTINGS.modelo_gemini
FALLBACK_MODEL = SETTINGS.fallback_model
MODELO_SCOUT = SETTINGS.modelo_scout

GROQ_API_KEY = SETTINGS.groq_api_key
GROQ_MODEL = SETTINGS.groq_model
GROQ_ATIVO = SETTINGS.groq_ativo

DIT_API_KEY = SETTINGS.dit_api_key
DIT_MODEL = SETTINGS.dit_model
DIT_ATIVO = SETTINGS.dit_ativo

LIMIAR_VIDEO_LONGO_SEGUNDOS = SETTINGS.limiar_video_longo_segundos
DURACAO_CHUNK_SEGUNDOS = SETTINGS.duracao_chunk_segundos

CANON_DIR = SETTINGS.canon_dir
ALIASES_PATH = SETTINGS.aliases_path
DECISOES_PATH = SETTINGS.decisoes_path
REVISAO_PATH = SETTINGS.revisao_path
CANON_THRESHOLD_FUSAO_AUTO = SETTINGS.canon_threshold_fusao_auto
CANON_THRESHOLD_REVISAO = SETTINGS.canon_threshold_revisao
CANON_BLOCKING_POR_ULTIMO_TOKEN = SETTINGS.canon_blocking_por_ultimo_token
CANON_APRENDER_ALIASES = SETTINGS.canon_aprender_aliases
CANON_ESCREVER_REVISAO = SETTINGS.canon_escrever_revisao
CANON_ESCREVER_DECISOES = SETTINGS.canon_escrever_decisoes

GEMINI_MAX_TENTATIVAS = SETTINGS.gemini_max_tentativas
GEMINI_BACKOFF_BASE_SEGUNDOS = SETTINGS.gemini_backoff_base_segundos
GEMINI_BACKOFF_TETO_SEGUNDOS = SETTINGS.gemini_backoff_teto_segundos
GEMINI_BACKOFF_JITTER = SETTINGS.gemini_backoff_jitter
GEMINI_BACKOFF_BASE_429 = SETTINGS.gemini_backoff_base_429
GEMINI_BACKOFF_BASE_503 = SETTINGS.gemini_backoff_base_503
GEMINI_RESPEITAR_RETRY_AFTER = SETTINGS.gemini_respeitar_retry_after

CACHE_ATIVO = SETTINGS.cache_ativo
CACHE_DIR_NAME = SETTINGS.cache_dir_name
CACHE_VERSAO = SETTINGS.cache_versao

BIBLIOTECA_CALIBRE_PADRAO: BibliotecaCalibreConfig | None = SETTINGS.biblioteca_calibre_padrao
BIBLIOTECAS_CALIBRE_CONHECIDAS: list[BibliotecaCalibreConfig] = list(
    SETTINGS.bibliotecas_calibre_conhecidas
)
PASTA_CACHE_CALIBRE_PADRAO = SETTINGS.pasta_cache_calibre_padrao

ZOTERO_DATA_DIR: Path | None = SETTINGS.zotero_data_dir
ZOTERO_ATIVADO = SETTINGS.zotero_ativado
BIBLIOTECA_ZOTERO_PADRAO: BibliotecaZoteroConfig | None = SETTINGS.biblioteca_zotero_padrao
BIBLIOTECAS_ZOTERO_CONHECIDAS: list[BibliotecaZoteroConfig] = list(
    SETTINGS.bibliotecas_zotero_conhecidas
)

PROFUNDIDADE_CITACOES_PADRAO = SETTINGS.profundidade_citacoes_padrao
PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS = SETTINGS.pausa_entre_videos_fio_segundos
PAUSA_ENTRE_BLOCOS_SEGUNDOS = SETTINGS.pausa_entre_blocos_segundos
