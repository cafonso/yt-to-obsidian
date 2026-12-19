import os
from pathlib import Path
from dataclasses import dataclass

try:
    from dotenv import load_dotenv
    
    # Carrega .env ao lado deste ficheiro, antes de ler qualquer variável.
    load_dotenv(
        dotenv_path=Path(__file__).resolve().parent / ".env",
        override=False,
    )
except ImportError:
    pass

# ---------------------------------------------------------------------------
# Cofre do Obsidian (obrigatório)
# ---------------------------------------------------------------------------

# O caminho real vem do .env (OBSIDIAN_VAULT_PATH); fallback genérico.
DEFAULT_VAULT_PATH = os.environ.get("OBSIDIAN_VAULT_PATH", "Obsidian Vault")

# Pastas organizadas dentro do cofre (nomes limpos e universais)
PASTA_VIDEOS = "Videos"
PASTA_PESSOAS = "Pessoas"
PASTA_LIVROS = "Livros"
PASTA_TEMAS = "Temas"
PASTA_ARTEFACTOS = "Artefactos"
PASTA_ORGANIZACOES = "Organizações"

COFRE_PADRAO = Path(DEFAULT_VAULT_PATH)

LIVRO_REGISTO = COFRE_PADRAO / "logs" / "yt_obsidian.log"
LOG_LEVEL = "INFO"

# Subtipos válidos para artefactos (usado para normalização defensiva)
SUBTIPOS_ARTEFACTO = {
    "modelo", "framework", "ferramenta", "agente",
    "tecnica", "hardware", "plataforma", "dataset",
}

# Modelo Gemini predefinido
MODELO_GEMINI = os.environ.get("GEMINI_MODEL", "gemini-3.6-flash")
FALLBACK_MODEL = os.environ.get("FALLBACK_MODEL", "gemini-3.5-flash-lite")
MODELO_SCOUT = os.environ.get("MODELO_SCOUT", "gemini-2.5-flash-lite")

# Fallback
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_ATIVO = bool(GROQ_API_KEY)

# Fallback2
DIT_API_KEY = os.environ.get("DIT_API_KEY", "").strip()
DIT_MODEL = os.environ.get("DIT_MODEL", "google/gpt-6.2-astra")
DIT_ATIVO = bool(DIT_API_KEY)

# Parâmetros para processamento de vídeos longos (fatiamento Map-Reduce)
LIMIAR_VIDEO_LONGO_SEGUNDOS = int(os.environ.get("LIMIAR_VIDEO_LONGO", 45 * 60))  # 45 minutos
DURACAO_CHUNK_SEGUNDOS = int(os.environ.get("DURACAO_CHUNK", 30 * 60))             # 30 minutos por fatia

# ---------------------------------------------------------------------------
# Canonicalização de entidades
# ---------------------------------------------------------------------------

# Caminhos dos ficheiros de suporte à canonicalização.
# Por omissão, usam uma subpasta escondida dentro do vault do Obsidian.
# Podes sobrepor tudo com CANON_DIR ou cada var individualmente.
CANON_DIR = Path(os.environ.get("CANON_DIR", Path(DEFAULT_VAULT_PATH) / ".canonicalizacao"))
ALIASES_PATH = Path(os.environ.get("ALIASES_PATH", CANON_DIR / "aliases.yaml"))
DECISOES_PATH = Path(os.environ.get("DECISOES_PATH", CANON_DIR / "decisoes.jsonl"))
REVISAO_PATH = Path(os.environ.get("REVISAO_PATH", CANON_DIR / "revisao.md"))

# Thresholds de fusão fuzzy (0–100). Valores mais altos = menos fusões automáticas.
CANON_THRESHOLD_FUSAO_AUTO = int(os.environ.get("CANON_THRESHOLD_FUSAO_AUTO", 95))
CANON_THRESHOLD_REVISAO = int(os.environ.get("CANON_THRESHOLD_REVISAO", 85))

# Se True, o fuzzy só compara nomes que partilham o último token (blocking).
# Se False, compara contra todos os canónicos do tipo (mais lento, mais abrangente).
CANON_BLOCKING_POR_ULTIMO_TOKEN = os.environ.get("CANON_BLOCKING_POR_ULTIMO_TOKEN", "1") == "1"

# Se True, cada fusão confirmada é gravada em aliases.yaml para uso futuro.
CANON_APRENDER_ALIASES = os.environ.get("CANON_APRENDER_ALIASES", "1") == "1"

# Se True, escreve revisao.md (pares ambíguos) e decisoes.jsonl (auditoria).
CANON_ESCREVER_REVISAO = os.environ.get("CANON_ESCREVER_REVISAO", "1") == "1"
CANON_ESCREVER_DECISOES = os.environ.get("CANON_ESCREVER_DECISOES", "1") == "1"

# DECISÕES ROTAÇÃO E DIMENSÃO
DECISOES_MAX_BYTES = 2 * 1024 * 1024
DECISOES_MAX_BACKUPS = 3

# ---------------------------------------------------------------------------
# Retry / backoff nas chamadas ao Gemini
# ---------------------------------------------------------------------------

# Número máximo de tentativas por chamada (inclui a primeira).
GEMINI_MAX_TENTATIVAS = int(os.environ.get("GEMINI_MAX_TENTATIVAS", 5))

# Backoff exponencial: espera = base * 2^(tentativa-1), limitada ao teto.
GEMINI_BACKOFF_BASE_SEGUNDOS = float(os.environ.get("GEMINI_BACKOFF_BASE", 5.0))
GEMINI_BACKOFF_TETO_SEGUNDOS = float(os.environ.get("GEMINI_BACKOFF_TETO", 120.0))

# Jitter (fração aleatória adicionada/subtraída) para evitar thundering herd.
GEMINI_BACKOFF_JITTER = float(os.environ.get("GEMINI_BACKOFF_JITTER", 0.2))

# Bases específicas por tipo de erro (opcional; se None, usa a base geral).
GEMINI_BACKOFF_BASE_429 = float(os.environ.get("GEMINI_BACKOFF_BASE_429", 15.0))
GEMINI_BACKOFF_BASE_503 = float(os.environ.get("GEMINI_BACKOFF_BASE_503", 5.0))

# Se True, tenta ler o header Retry-After da resposta e respeitá-lo.
GEMINI_RESPEITAR_RETRY_AFTER = os.environ.get("GEMINI_RESPEITAR_RETRY_AFTER", "1") == "1"

# ---------------------------------------------------------------------------
# Cache local de respostas LLM
# ---------------------------------------------------------------------------
CACHE_ATIVO = os.environ.get("CACHE_ATIVO", "1") == "1"
CACHE_DIR_NAME = os.environ.get("CACHE_DIR_NAME", ".cache_llm")
CACHE_VERSAO = os.environ.get("CACHE_VERSAO", "v1")

# ---------------------------------------------------------------------------
# Integração com Calibre (catálogo em cache por biblioteca)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class BibliotecaCalibreConfig:
    nome: str
    caminho: Path
    url_nome: str = ""


# ALTERADO: sem fallback. Se CALIBRE_LIBRARY_PATH não estiver definido,
# BIBLIOTECA_CALIBRE_PADRAO fica None e o Calibre é simplesmente desativado.
_calibre_path = os.environ.get("CALIBRE_LIBRARY_PATH", "").strip()

BIBLIOTECA_CALIBRE_PADRAO: BibliotecaCalibreConfig | None = (
    BibliotecaCalibreConfig(
        nome="Principal",
        caminho=Path(_calibre_path),
        url_nome=os.environ.get("CALIBRE_LIBRARY_URL_NAME", ""),
    )
    if _calibre_path
    else None
)

# Podes acrescentar outras bibliotecas aqui para alternar rapidamente em main.py / app.py
BIBLIOTECAS_CALIBRE_CONHECIDAS: list[BibliotecaCalibreConfig] = (
    [BIBLIOTECA_CALIBRE_PADRAO] if BIBLIOTECA_CALIBRE_PADRAO else []
)

# Pasta .cache relativa à pasta de onde a aplicação é executada (sobreponível em main.py / app.py)
PASTA_CACHE_CALIBRE_PADRAO = Path(os.environ.get("CALIBRE_CACHE_DIR", ".cache"))

# ---------------------------------------------------------------------------
# Integração com Zotero (catálogo local de artigos e PDFs)
# ---------------------------------------------------------------------------
# ALTERADO: sem fallback. Se ZOTERO_DATA_DIR não estiver definido,
# ZOTERO_DATA_DIR fica None e o Zotero é desativado.
_zotero_path = os.environ.get("ZOTERO_DATA_DIR", "").strip()
ZOTERO_DATA_DIR: Path | None = Path(_zotero_path) if _zotero_path else None

ZOTERO_ATIVADO = (
    os.environ.get("ZOTERO_ATIVADO", "1").strip().lower()
    not in {"0", "false", "nao", "não"}
    and ZOTERO_DATA_DIR is not None
)

# ---------------------------------------------------------------------------
# Cadeia reticular de vídeos citados (profundidade máxima na nota)
# ---------------------------------------------------------------------------
try:
    PROFUNDIDADE_CITACOES_PADRAO = max(
        0, int(os.environ.get("PROFUNDIDADE_CITACOES_PADRAO", "2"))
    )
except ValueError:
    PROFUNDIDADE_CITACOES_PADRAO = 2
