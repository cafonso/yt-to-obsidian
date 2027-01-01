"""Resiliência, retry e cadeia de fallback para fornecedores LLM.

Centraliza a exceção `QuotaExhaustedError`, o cálculo de backoff exponencial com
jitter/`Retry-After`, as chamadas ao Gemini com retry e o helper partilhado para
fornecedores OpenAI-compatible (Groq e DIT.ai).
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from typing import Any, Callable, Optional

import config
from utils import emitir_progresso

try:
    from google.genai import types
except ImportError:  # pragma: no cover
    types = Any  # type: ignore[misc,assignment]


class QuotaExhaustedError(Exception):
    """Levantada quando a API Gemini devolve 429 RESOURCE_EXHAUSTED (quota esgotada)."""

    indice: int | None
    total: int | None

    def __init__(
        self,
        mensagem: str,
        contexto: str = "video",
        indice: int | None = None,
        total: int | None = None,
    ):
        super().__init__(mensagem)
        self.contexto = contexto
        self.indice = indice
        self.total = total


_CODIGOS_OU_TOKENS_TRANSITORIOS = (
    "500",
    "internal",
    "503",
    "unavailable",
    "504",
    "deadlineexceeded",
    "deadline exceeded",
    "timed out",
    "timeout",
)

# Os tokens estão em minúsculas; o teste faz lower() do erro.
_TOKENS_QUOTA_ESGOTADA = (
    "429",
    "resource_exhausted",
    "perday",
    "per day",
)

_TOKENS_QUOTA_DIARIA = (
    "perday",
    "per day",
    "daily",
    "requestsperday",
    "tokensperday",
    "quota_limit_per_day",
)


def eh_erro_transitorio(exc: Exception, quota_diaria: bool = False) -> bool:
    if quota_diaria:
        return False

    texto = f"{type(exc).__name__} {exc}".lower()
    return any(token in texto for token in _CODIGOS_OU_TOKENS_TRANSITORIOS)


def _codigo_http_excecao(exc: Exception) -> str:
    codigo = (
        getattr(exc, "code", None)
        or getattr(exc, "status_code", None)
        or getattr(getattr(exc, "response", None), "status_code", None)
    )
    return str(codigo).strip() if codigo is not None else ""


def eh_erro_429(exc: Exception) -> bool:
    """Devolve True se a exceção corresponder a HTTP 429 / RESOURCE_EXHAUSTED."""
    if _codigo_http_excecao(exc) == "429":
        return True
    erro_lower = str(exc).lower()
    return any(t in erro_lower for t in _TOKENS_QUOTA_ESGOTADA)


def eh_quota_diaria(exc: Exception) -> bool:
    """Devolve True se o erro 429 indicar esgotamento de quota diária (sem retry útil)."""
    erro_lower = str(exc).lower()
    return any(t in erro_lower for t in _TOKENS_QUOTA_DIARIA)


def extrair_retry_after(erro_str: str) -> Optional[float]:
    """Extrai o valor de espera sugerido (segundos) da mensagem de erro, se existir."""
    padroes = (
        r'retry[_\- ]?after\s*[:=]\s*"?(\d+(?:\.\d+)?)\s*s?"?',
        r'retryDelay["\']?\s*[:=]\s*["\']?(\d+(?:\.\d+)?)\s*s?["\']?',
        r'please\s+retry\s+in\s+(\d+(?:\.\d+)?)\s*s',
    )
    for padrao in padroes:
        m = re.search(padrao, erro_str, re.IGNORECASE)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                continue
    return None


def calcular_espera(tentativa: int, erro_str: str) -> float:
    """Calcula a espera (segundos) para a tentativa N (1-indexed) em erros transitórios ou 429."""
    erro_lower = erro_str.lower()

    if "429" in erro_str or "resource_exhausted" in erro_lower:
        base = config.GEMINI_BACKOFF_BASE_429
    elif "503" in erro_str or "unavailable" in erro_lower:
        base = config.GEMINI_BACKOFF_BASE_503
    else:
        base = config.GEMINI_BACKOFF_BASE_SEGUNDOS

    espera = base * (2 ** (tentativa - 1))
    espera = min(espera, config.GEMINI_BACKOFF_TETO_SEGUNDOS)

    if config.GEMINI_BACKOFF_JITTER > 0:
        fator = 1.0 + random.uniform(-config.GEMINI_BACKOFF_JITTER, config.GEMINI_BACKOFF_JITTER)
        espera = max(1.0, espera * fator)

    if config.GEMINI_RESPEITAR_RETRY_AFTER:
        ra = extrair_retry_after(erro_str)
        if ra is not None:
            espera = min(ra, config.GEMINI_BACKOFF_TETO_SEGUNDOS)

    return espera


class _ParsedResponse:
    """Wrapper mínimo compatível com `response.parsed` do SDK google-genai."""

    def __init__(self, parsed: Any):
        self.parsed = parsed


def chamar_gemini_com_retry(
    client: Any,
    modelo: str,
    conteudos: list,
    config_obj: Any,
    max_tentativas: Optional[int] = None,
    sleep_fn: Callable[[float], None] = time.sleep,
):
    if max_tentativas is None:
        max_tentativas = config.GEMINI_MAX_TENTATIVAS

    for tentativa in range(1, max_tentativas + 1):
        try:
            emitir_progresso(
                f"    📡 A aguardar resposta do Gemini ({modelo}) [tentativa {tentativa}/{max_tentativas}]..."
            )
            return client.models.generate_content(
                model=modelo,
                contents=conteudos,
                config=config_obj,
            )
        except Exception as e:
            erro_str = str(e)

            if eh_erro_429(e):
                if eh_quota_diaria(e) or tentativa >= max_tentativas:
                    raise QuotaExhaustedError(
                        f"Quota da API Gemini esgotada: {erro_str[:200]}"
                    ) from e

                espera = calcular_espera(tentativa, erro_str)
                emitir_progresso(
                    f"    ⚠️ Limite temporário 429 ({erro_str[:60]}...). "
                    f"A aguardar {espera:.1f}s antes da tentativa {tentativa + 1}/{max_tentativas}...",
                    nivel=logging.WARNING,
                )
                sleep_fn(espera)
                continue

            if not eh_erro_transitorio(e, quota_diaria=False) or tentativa >= max_tentativas:
                raise

            espera = calcular_espera(tentativa, erro_str)
            emitir_progresso(
                f"    ⚠️ Erro/Timeout ({erro_str[:60]}...). "
                f"A aguardar {espera:.1f}s antes da tentativa {tentativa + 1}/{max_tentativas}...",
                nivel=logging.WARNING,
            )
            sleep_fn(espera)


def conteudos_tem_anexo_nao_textual(conteudos: list) -> bool:
    """Devolve True se a lista de conteúdos incluir anexos multimodais (ex.: ficheiro de áudio)."""
    return any(not isinstance(item, str) for item in (conteudos or []))


def chamar_openai_compativel(
    client: Any,
    nome_provedor: str,
    modelo: str,
    modelo_default: str,
    conteudos: list,
    config_obj: Any,
) -> _ParsedResponse:
    """Chama um fornecedor OpenAI-compatible (Groq, DIT.ai) com JSON mode + Pydantic."""
    if not client:
        raise RuntimeError(f"Cliente {nome_provedor} não disponível.")

    if conteudos_tem_anexo_nao_textual(conteudos):
        raise ValueError(
            f"{nome_provedor} não suporta anexos multimodais/áudio (apenas texto)."
        )

    schema = getattr(config_obj, "response_schema", None)
    if schema is None:
        raise ValueError(f"Schema Pydantic necessário para o fallback {nome_provedor}.")

    modelo_final = (modelo or "").strip() or modelo_default
    prompt = "\n\n".join(c for c in conteudos if isinstance(c, str))

    system = (
        "Responde EXCLUSIVAMENTE com um objeto JSON válido que respeite o schema pedido. "
        "Não incluas markdown, explicações nem texto fora do JSON."
    )

    try:
        json_schema = schema.model_json_schema()
    except Exception:
        json_schema = {}

    user_prompt = (
        f"{prompt}\n\nSCHEMA JSON ESPERADO:\n"
        f"{json.dumps(json_schema, indent=2, ensure_ascii=False)}"
    )

    try:
        completion = client.chat.completions.create(
            model=modelo_final,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_prompt},
            ],
            temperature=getattr(config_obj, "temperature", 0.2),
            response_format={"type": "json_object"},
            max_tokens=8192,
        )
        raw = completion.choices[0].message.content
        data = json.loads(raw)
        parsed = schema.model_validate(data)
        return _ParsedResponse(parsed)
    except Exception as e:
        raise RuntimeError(f"Falha no {nome_provedor} ({modelo_final}): {e}") from e


def executar_com_fallback(tentativas: list[tuple[str, Callable[[str], Any], str]]):
    """Tenta uma sequência ordenada de `(nome, funcao, modelo)` até um funcionar."""
    erros: list[str] = []
    ultimo_erro: Optional[Exception] = None

    for nome, funcao, modelo_usar in tentativas:
        try:
            emitir_progresso(f"    → A tentar {nome} ({modelo_usar})...")
            return funcao(modelo_usar)
        except Exception as e:
            ultimo_erro = e
            erros.append(f"{nome}: {e}")
            emitir_progresso(
                f"    ⚠️ {nome} falhou: {str(e)[:120]}",
                nivel=logging.WARNING,
            )
            continue

    if len(tentativas) == 1 and ultimo_erro is not None:
        raise ultimo_erro

    raise RuntimeError("Todos os fornecedores falharam:\n" + "\n".join(erros))
