"""Utilitários puros de YAML, Markdown, sanitização de nomes e validação de links."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import re
import sys
from typing import Any, List, Optional

from utils import verificar_link_ativo

logger = logging.getLogger("yt_obsidian")

_RESERVADOS_WINDOWS = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *{f"COM{i}" for i in range(1, 10)},
    *{f"LPT{i}" for i in range(1, 10)},
}


def _escapar_yaml_str(valor: Any) -> str:
    """Escapa aspas e quebras de linha para valores em aspas duplas no YAML."""
    texto = "" if valor is None else str(valor)
    return texto.replace("\\", "\\\\").replace('"', '\\"').replace("\r\n", " ").replace("\n", " ")


def _yaml_lista(chave: str, valores: List[str], indent: int = 0) -> str:
    """Gera uma lista em bloco YAML (`chave: []` se vazia) para evitar `[[[X]]]`."""
    prefixo = " " * indent
    if not valores:
        return f"{prefixo}{chave}: []\n"
    linhas = [f"{prefixo}{chave}:"]
    for v in valores:
        linhas.append(f'{prefixo}  - "{_escapar_yaml_str(v)}"')
    return "\n".join(linhas) + "\n"


def _sanitizar_blockquote(texto: Optional[str]) -> str:
    """Garante que blocos de citação multi-linha mantêm `> ` sem duplicar prefixos."""
    if not texto:
        return ""
    linhas = []
    for linha in str(texto).splitlines():
        linha_limpa = linha.lstrip()
        if linha_limpa.startswith(">"):
            linha_limpa = linha_limpa[1:].lstrip()
        linhas.append(f"> {linha_limpa}" if linha_limpa else ">")
    return "\n".join(linhas)


def _correr_async(coro):
    """Executa uma coroutine de forma segura mesmo com um event loop ativo."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    def _runner():
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_runner).result()


_PADRAO_MARCADOR_CAPITULO = re.compile(
    r"\b(?:chapter|cap[íi]tulo|cap\.?)\s*[-:#]?\s*(\d+[a-zA-Z0-9._-]*)\b",
    re.IGNORECASE,
)
_PADRAO_MARCADOR_PARTE = re.compile(
    r"\b(?:part|parte|pt\.?)\s*[-:#]?\s*(\d+[a-zA-Z0-9._-]*)\b",
    re.IGNORECASE,
)
_PADRAO_MARCADOR_EPISODIO = re.compile(
    r"\b(?:episode|epis[óo]dio|ep\.?)\s*[-:#]?\s*(\d+[a-zA-Z0-9._-]*)\b",
    re.IGNORECASE,
)


def _extrair_marcador_sequencia(texto: str) -> Optional[str]:
    """Extrai abreviatura limpa (sem '#') para capítulo, parte ou episódio, se existir."""
    for padrao, prefixo in (
        (_PADRAO_MARCADOR_CAPITULO, "Cap."),
        (_PADRAO_MARCADOR_PARTE, "Parte"),
        (_PADRAO_MARCADOR_EPISODIO, "Ep."),
    ):
        match = padrao.search(texto)
        if match:
            numero = match.group(1).strip("._-")
            return f"{prefixo} {numero}"
    return None


_CHARS_CONTROLE_RE = re.compile(r"[\x00-\x1f\x7f]")
_CHARS_INVALIDOS_WINDOWS_RE = re.compile(r'[<>:"/\\|?*]')
_CHARS_COLCHETES_OBSIDIAN_RE = re.compile(r"[\[\]]")


def _sanitizar_nome_obsidian(texto: str) -> str:
    """Normaliza caracteres inválidos no Windows e os que quebram `[[wikilinks]]` no Obsidian."""
    limpo = _CHARS_CONTROLE_RE.sub("", texto or "")
    limpo = _CHARS_INVALIDOS_WINDOWS_RE.sub("", limpo)
    # Colchetes quebram [[wikilinks]] no Obsidian: substituir por separador legível.
    limpo = _CHARS_COLCHETES_OBSIDIAN_RE.sub(" - ", limpo)
    # `#` cria âncora de cabeçalho e `^`/`~` são sintaxe especial no Obsidian.
    limpo = limpo.replace("#", "").replace("^", "-").replace("~", "-")
    limpo = re.sub(r"\s+", " ", limpo).strip()
    limpo = re.sub(r"\s+-(?:\s+-)+\s+", " - ", limpo)
    limpo = re.sub(r"^(?:-\s+)+|(?:\s+-)+$", "", limpo).strip()
    return limpo.rstrip(" .")


def _finalizar_nome_ficheiro(candidato: str, limite: int = 120) -> str:
    """Aplica sanitização final, reservados do Windows e limite máximo de caracteres."""
    limpo = _sanitizar_nome_obsidian(candidato)
    if limpo.upper() in _RESERVADOS_WINDOWS:
        limpo = f"_{limpo}"
    limpo = (limpo[:limite]).rstrip(" .")
    limpo = re.sub(r"(?:\s+-)+$", "", limpo).rstrip(" .")
    return limpo or "Nota"


_URL_COM_TIL_RE = re.compile(r"(?:https?://|calibre://)\S*~\S*", re.IGNORECASE)


def _sanitizar_til_conteudo(conteudo: str) -> str:
    """Substitui '~' por '-' no texto das notas, preservando URLs que contenham '~'."""
    if "~" not in conteudo:
        return conteudo

    urls_preservadas: list[str] = []

    def _guardar_url(match: re.Match[str]) -> str:
        urls_preservadas.append(match.group(0))
        return f"__URL_TIL_PLACEHOLDER_{len(urls_preservadas) - 1}__"

    texto_protegido = _URL_COM_TIL_RE.sub(_guardar_url, conteudo)
    texto_limpo = texto_protegido.replace("~", "-")

    for idx, url in enumerate(urls_preservadas):
        texto_limpo = texto_limpo.replace(f"__URL_TIL_PLACEHOLDER_{idx}__", url)

    return texto_limpo


def limpar_nome_ficheiro(nome: str, limite: int = 120) -> str:
    """
    Remove caracteres inválidos e normaliza nomes de ficheiros no Windows e Obsidian
    (incluindo `[`, `]`, `#`, `^`, `|` e `~` que quebram `[[wikilinks]]`).
    Quando o nome excede `limite` caracteres, preserva marcadores de capítulo/parte/episódio
    (ex.: 'Cap. 4', 'Parte 2', 'Ep. 7') sem recorrer a '#'.
    """
    nome_limpo = _sanitizar_nome_obsidian(nome)

    if not nome_limpo:
        return "Nota"

    if len(nome_limpo) <= limite:
        return _finalizar_nome_ficheiro(nome_limpo, limite=limite)

    marcador = _extrair_marcador_sequencia(nome_limpo)
    if marcador:
        sufixo = f" - {marcador}"
        orcamento_base = max(1, limite - len(sufixo))
        base_cortada = nome_limpo[:orcamento_base].rstrip(" -–—.,:")
        # Evita duplicar o marcador no final se já aparece no fim da base cortada
        if not base_cortada.lower().endswith(marcador.lower()):
            combinado = f"{base_cortada}{sufixo}" if base_cortada else marcador
            return _finalizar_nome_ficheiro(combinado, limite=limite)

    return _finalizar_nome_ficheiro(nome_limpo, limite=limite)


def _obter_verificador_link():
    """Permite monkeypatch tanto em `vault_writer` como em `vault.core` nos testes."""
    vw_mod = sys.modules.get("vault_writer")
    if vw_mod is not None and hasattr(vw_mod, "verificar_link_ativo"):
        return vw_mod.verificar_link_ativo
    core_mod = sys.modules.get("vault.core")
    if core_mod is not None and hasattr(core_mod, "verificar_link_ativo"):
        return core_mod.verificar_link_ativo
    return verificar_link_ativo


async def _validar_lista_recursos_async(
    recursos: List[str],
    timeout: float = 3.5,
    max_concorrencia: int = 10,
) -> List[str]:
    """Verifica todos os URLs de cada recurso em paralelo com limite de concorrência."""
    if not recursos:
        return []

    semaforo = asyncio.Semaphore(max_concorrencia)
    verificador = _obter_verificador_link()

    async def _validar_url(url: str) -> bool:
        async with semaforo:
            try:
                return await asyncio.to_thread(verificador, url, timeout)
            except Exception:
                return False

    async def processar_item(recurso: str) -> str:
        urls = re.findall(r"https?://[^\s\]\)]+", recurso)
        if not urls:
            return recurso

        urls_limpos = [u.rstrip(".,;:") for u in urls]
        resultados = await asyncio.gather(*(_validar_url(u) for u in urls_limpos))
        if all(resultados):
            return recurso

        inativos = [u for u, ok in zip(urls_limpos, resultados) if not ok]
        sufixo = " ⚠️ *(Link possivelmente inativo: " + ", ".join(inativos) + ")*"
        return f"{recurso}{sufixo}"

    return await asyncio.gather(*(processar_item(r) for r in recursos))


def validar_recursos_externos(recursos: List[str], ativar: bool = True) -> List[str]:
    """Ponto de entrada síncrono para validar links externos de forma segura."""
    if not recursos or not ativar:
        return recursos
    try:
        return _correr_async(_validar_lista_recursos_async(recursos))
    except Exception as exc:
        logger.warning("Validação de links falhou, a devolver originais: %s", exc)
        return recursos


_SECCOES_GERADAS_PADRAO = {
    "📝 Resumo Executivo",
    "📝 Resumo da Palestra",
    "💡 Principais Takeaways",
    "📊 Métricas & Números Chave",
    "⚠️ Tensões, Riscos & Mitos Desmontados",
    "⚠️ Tensões & Limitações",
    "📅 Agenda & Previsões Futuras",
    "📅 Previsões & Futuro",
    "👤 Pessoas Mencionadas",
    "📚 Livros, Artigos & Papers Citados",
    "🎬 Vídeos Citados / Referenciados",
    "🕸️ Cadeia de Vídeos Citados",
    "🏢 Organizações & Entidades",
    "🏢 Organizações Citadas",
    "🧩 Artefactos (Modelos, Frameworks, Ferramentas, Hardware...)",
    "🧩 Artefactos & Ferramentas",
    "🔗 Links & Recursos Mencionados",
    "🔗 Recursos & Links",
    "⏱️ Capítulos / Linha Temporal",
    "🏷️ Temas Abordados",
    "🏷️ Temas",
}

_SECCOES_MOC_GERADAS = {
    "🎯 Sequência Principal",
    "🎁 Bónus e Complementares",
    "🗂️ Resumos dos Vídeos",
}


def _extrair_seccoes_manuais(conteudo: str) -> List[str]:
    """Extrai secções H2 (`## ...`) do ficheiro existente que não são geradas automaticamente."""
    corpo = re.sub(r"^---\r?\n[\s\S]*?\r?\n---\r?\n?", "", conteudo, count=1)
    partes = re.split(r"(?m)^(?=##\s+)", corpo)

    geradas_norm = {
        re.sub(r"\s+", " ", s).strip().casefold()
        for s in (_SECCOES_GERADAS_PADRAO | _SECCOES_MOC_GERADAS)
    }

    manuais: List[str] = []
    vistos: set[str] = set()

    for parte in partes:
        parte_limpa = parte.strip()
        if not parte_limpa.startswith("## "):
            continue

        titulo = parte_limpa.splitlines()[0][3:].strip()
        titulo_norm = re.sub(r"\s+", " ", titulo).casefold()

        # Ignora secções geradas (exatas ou com sufixo/prefixo residual)
        if (
            titulo_norm in geradas_norm
            or "sequência principal" in titulo_norm
            or "bónus e complementares" in titulo_norm
            or "resumos dos vídeos" in titulo_norm
        ):
            continue

        # Remove separadores `---` soltos no início/fim da secção
        corpo_sec = re.sub(r"(?:\n---\s*)+$", "", parte_limpa).strip()
        corpo_sec = re.sub(r"^(?:---\s*\n)+", "", corpo_sec).strip()
        if not corpo_sec:
            continue

        chave = re.sub(r"\s+", " ", corpo_sec).casefold()
        if chave in vistos:
            continue
        vistos.add(chave)
        manuais.append(corpo_sec)

    return manuais


def _extrair_conteudo_preexistente(
    conteudo: str,
    *,
    rotulo_seccao: str = "## 📝 Notas Pré-existentes",
) -> List[str]:
    """Extrai conteúdo manual/pré-existente de uma nota para anexar após a estrutura atual.

    - Se a nota já contém secções geradas automaticamente (`_SECCOES_GERADAS_PADRAO`),
      devolve apenas as secções H2 manuais (`_extrair_seccoes_manuais`).
    - Se a nota não contém secções geradas (ex.: nota antiga livre com `###`, texto solto
      ou imagens), preserva também o corpo pré-existente sob `rotulo_seccao`.
    """
    corpo = re.sub(r"^---[ \t]*\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)", "", conteudo, count=1).strip()
    if not corpo:
        return []

    geradas_norm = {
        re.sub(r"\s+", " ", s).strip().casefold()
        for s in (_SECCOES_GERADAS_PADRAO | _SECCOES_MOC_GERADAS)
    }

    partes = re.split(r"(?m)^(?=##\s+)", corpo)
    tem_seccao_gerada = False
    for parte in partes:
        parte_limpa = parte.strip()
        if parte_limpa.startswith("## "):
            titulo = parte_limpa.splitlines()[0][3:].strip()
            titulo_norm = re.sub(r"\s+", " ", titulo).casefold()
            if (
                titulo_norm in geradas_norm
                or "sequência principal" in titulo_norm
                or "bónus e complementares" in titulo_norm
                or "resumos dos vídeos" in titulo_norm
            ):
                tem_seccao_gerada = True
                break

    manuais = _extrair_seccoes_manuais(conteudo)
    if tem_seccao_gerada:
        return manuais

    # Nota antiga sem estrutura gerada pela app: preserva também conteúdo livre / H3 antes de qualquer H2
    preambulo = ""
    if partes and not partes[0].strip().startswith("## "):
        preambulo = re.sub(r"(?:\n---\s*)+$", "", partes[0].strip()).strip()
        preambulo = re.sub(r"^(?:---\s*\n)+", "", preambulo).strip()

    resultado: List[str] = []
    if preambulo:
        resultado.append(f"{rotulo_seccao}\n\n{preambulo}")
    resultado.extend(manuais)
    return resultado
