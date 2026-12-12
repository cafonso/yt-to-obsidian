from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

NOME_FICHEIRO_ESTADO_SINCRONIZACAO = "ultima_sincronizacao_obras.json"


def resolver_caminho_estado_sincronizacao(
    caminho_estado: str | Path | None = None,
    pasta_cache: str | Path | None = None,
) -> Path:
    """Resolve o caminho padrão do ficheiro de estado da sincronização de obras."""
    if caminho_estado is not None and str(caminho_estado).strip():
        return Path(caminho_estado)

    if pasta_cache is not None and str(pasta_cache).strip():
        base_cache = Path(pasta_cache)
    else:
        try:
            import config

            base_cache = Path(getattr(config, "PASTA_CACHE_CALIBRE_PADRAO", ".cache"))
        except Exception:
            base_cache = Path(".cache")

    return base_cache / NOME_FICHEIRO_ESTADO_SINCRONIZACAO


def descrever_ultima_sincronizacao(
    caminho_estado: str | Path | None = None,
    fallback_dias: int = 7,
) -> str:
    """Devolve uma descrição curta da última sincronização para menus e UI."""
    ultimo = ler_ultima_sincronizacao(caminho_estado)
    if ultimo is not None:
        return ultimo.strftime("%Y-%m-%d %H:%M UTC")
    if fallback_dias > 0:
        return f"primeira execução (fallback {fallback_dias}d)"
    return "primeira execução"


def parse_data_utc(valor: Any) -> datetime | None:
    """Converte strings ISO, timestamps numéricos ou `datetime` para `datetime` UTC."""
    if valor is None:
        return None

    if isinstance(valor, datetime):
        dt = valor
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    if isinstance(valor, (int, float)):
        try:
            return datetime.fromtimestamp(float(valor), tz=timezone.utc)
        except (ValueError, OSError, OverflowError):
            return None

    texto = str(valor).strip()
    if not texto:
        return None

    try:
        num = float(texto)
        if texto.replace(".", "", 1).replace("-", "", 1).isdigit():
            return datetime.fromtimestamp(num, tz=timezone.utc)
    except ValueError:
        pass

    iso_texto = texto.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(iso_texto)
    except ValueError:
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d",
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y",
        ):
            try:
                dt = datetime.strptime(texto, fmt)
                break
            except ValueError:
                continue
        else:
            return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def ler_ultima_sincronizacao(caminho_estado: str | Path | None) -> datetime | None:
    """Lê o timestamp UTC da última sincronização bem-sucedida, ou `None` se não existir."""
    if not caminho_estado:
        return None
    caminho = Path(caminho_estado)
    if not caminho.is_file():
        return None

    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    if not isinstance(dados, dict):
        return None

    return parse_data_utc(dados.get("ultima_sincronizacao_utc"))


def registar_ultima_sincronizacao(
    caminho_estado: str | Path | None,
    instante_utc: datetime | None = None,
) -> Path | None:
    """Grava de forma atómica o timestamp UTC da última sincronização bem-sucedida."""
    if not caminho_estado:
        return None

    caminho = Path(caminho_estado)
    caminho.parent.mkdir(parents=True, exist_ok=True)

    dt_utc = parse_data_utc(instante_utc) or datetime.now(timezone.utc)
    payload = {
        "ultima_sincronizacao_utc": dt_utc.isoformat(),
    }
    conteudo = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    fd, tmp_nome = tempfile.mkstemp(
        prefix=".tmp_sync_obras_",
        suffix=".json",
        dir=str(caminho.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(conteudo)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_nome, caminho)
    except Exception:
        try:
            if os.path.exists(tmp_nome):
                os.unlink(tmp_nome)
        except OSError:
            pass
        raise

    return caminho