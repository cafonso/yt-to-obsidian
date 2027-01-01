from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
import tempfile
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from rapidfuzz import fuzz

logger = logging.getLogger("yt_obsidian")

try:
    from config import ZOTERO_DATA_DIR
except ImportError:
    ZOTERO_DATA_DIR = None
    
TIPOS_ACADEMICOS_PADRAO = (
    "preprint",
    "journalArticle",
    "conferencePaper",
    "webpage",
    "blogPost",
    "forumPost",
    "magazineArticle",
    "newspaperArticle",
    "document",
)


@dataclass
class AnexoPdfZotero:
    att_key: str
    titulo_ficheiro: str
    uri_pdf: str
    caminho_local: Optional[str]
    existe_localmente: bool
    link_mode: int


@dataclass
class AnexoSnapshotZotero:
    att_key: str
    titulo_ficheiro: str
    uri_zotero: str
    caminho_local: Optional[str]
    existe_localmente: bool
    link_mode: int


@dataclass
class EntradaZotero:
    item_id: int
    key: str
    item_type: str
    titulo: str
    autores: list[str] = field(default_factory=list)
    data: str = ""
    doi: str = ""
    url: str = ""
    anexos_pdf: list[AnexoPdfZotero] = field(default_factory=list)
    anexos_snapshot: list[AnexoSnapshotZotero] = field(default_factory=list)
    data_adicao: str = ""

    @property
    def uri_pdf_principal(self) -> Optional[str]:
        if not self.anexos_pdf:
            return None
        for anexo in self.anexos_pdf:
            if anexo.existe_localmente:
                return anexo.uri_pdf
        return self.anexos_pdf[0].uri_pdf

    @property
    def caminho_pdf_principal(self) -> Optional[str]:
        if not self.anexos_pdf:
            return None
        for anexo in self.anexos_pdf:
            if anexo.existe_localmente and anexo.caminho_local:
                return anexo.caminho_local
        return self.anexos_pdf[0].caminho_local

    @property
    def snapshot_principal(self) -> Optional[AnexoSnapshotZotero]:
        if not self.anexos_snapshot:
            return None
        for anexo in self.anexos_snapshot:
            if anexo.existe_localmente:
                return anexo
        return self.anexos_snapshot[0]

    @property
    def uri_snapshot_principal(self) -> Optional[str]:
        snap = self.snapshot_principal
        return snap.uri_zotero if snap is not None else None

    @property
    def caminho_snapshot_principal(self) -> Optional[str]:
        snap = self.snapshot_principal
        return snap.caminho_local if snap is not None else None


def _normalizar_texto(texto: str) -> str:
    """Normaliza acentos, pontuação e espaços para comparação robusta."""
    if not texto:
        return ""
    normalizado = unicodedata.normalize("NFKD", texto)
    sem_acentos = "".join(ch for ch in normalizado if not unicodedata.combining(ch))
    sem_acentos = sem_acentos.lower()
    sem_acentos = re.sub(r"[^a-z0-9]+", " ", sem_acentos)
    return re.sub(r"\s+", " ", sem_acentos).strip()


def _normalizar_doi(doi: str) -> str:
    """Extrai/normaliza um DOI limpo em minúsculas."""
    if not doi:
        return ""
    limpo = doi.strip().lower()
    limpo = re.sub(r"^https?://(dx\.)?doi\.org/", "", limpo)
    return limpo.strip()


def _normalizar_url_web(url: Optional[str]) -> str:
    """Devolve o URL se for um link web válido (http/https), ou string vazia."""
    if not url:
        return ""
    limpo = url.strip()
    if limpo.lower().startswith(("http://", "https://")):
        return limpo
    return ""


def _limpar_data_zotero(valor_data: Optional[str]) -> str:
    """Evita datas duplicadas concatenadas tipo '2018-10-30 2018-10-30'."""
    if not valor_data:
        return ""
    partes = [p.strip() for p in re.split(r"\s{2,}|\s+(?=\d{4})", valor_data.strip()) if p.strip()]
    if len(partes) == 2 and partes[0] == partes[1]:
        return partes[0]
    tokens = valor_data.strip().split()
    metade = len(tokens) // 2
    if len(tokens) >= 2 and len(tokens) % 2 == 0 and tokens[:metade] == tokens[metade:]:
        return " ".join(tokens[:metade])
    return valor_data.strip()


def _resolver_caminho_anexo(
    zotero_dir: Path,
    att_key: str,
    link_mode: int,
    raw_path: Optional[str],
    *,
    extensao_padrao: str = ".pdf",
    padrao_glob: str = "*.pdf",
) -> tuple[str, Optional[str], bool]:
    """
    Resolve nome do ficheiro, caminho local e existência de um anexo (PDF ou snapshot HTML) no Zotero.
    - link_mode in (0, 1): ficheiro em `storage/<att_key>/<nome>` (ou primeiro ficheiro correspondente na pasta).
    - link_mode == 2: ficheiro ligado num caminho local arbitrário.
    """
    pasta_storage = zotero_dir / "storage" / att_key
    nome_ficheiro = f"{att_key}{extensao_padrao}"
    caminho_resolvido: Optional[Path] = None

    if link_mode in (0, 1):
        if raw_path and raw_path.startswith("storage:"):
            nome_rel = raw_path.split("storage:", 1)[1].strip().lstrip("/\\")
            if nome_rel:
                nome_ficheiro = Path(nome_rel).name
                caminho_resolvido = pasta_storage / nome_rel

        if (not caminho_resolvido or not caminho_resolvido.exists()) and pasta_storage.is_dir():
            candidatos = sorted(pasta_storage.glob(padrao_glob))
            if candidatos:
                caminho_resolvido = candidatos[0]
                nome_ficheiro = candidatos[0].name
    elif link_mode == 2 and raw_path:
        caminho_resolvido = Path(raw_path)
        nome_ficheiro = caminho_resolvido.name or nome_ficheiro

    existe = bool(caminho_resolvido and caminho_resolvido.is_file())
    return (
        nome_ficheiro,
        str(caminho_resolvido) if caminho_resolvido else None,
        existe,
    )


def _resolver_caminho_pdf(
    zotero_dir: Path, att_key: str, link_mode: int, raw_path: Optional[str]
) -> tuple[str, Optional[str], bool]:
    return _resolver_caminho_anexo(
        zotero_dir,
        att_key,
        link_mode,
        raw_path,
        extensao_padrao=".pdf",
        padrao_glob="*.pdf",
    )


def _resolver_caminho_snapshot(
    zotero_dir: Path, att_key: str, link_mode: int, raw_path: Optional[str]
) -> tuple[str, Optional[str], bool]:
    return _resolver_caminho_anexo(
        zotero_dir,
        att_key,
        link_mode,
        raw_path,
        extensao_padrao=".html",
        padrao_glob="*.htm*",
    )


class CatalogoZotero:
    """Catálogo em memória de artigos, preprints e conferências do Zotero em modo read-only."""

    def __init__(
        self,
        zotero_dir: Path | str | None = None,
        carregar_ao_iniciar: bool = True,
        tipos_itens: tuple[str, ...] | list[str] | None = None,
    ) -> None:
        destino = zotero_dir if zotero_dir is not None else ZOTERO_DATA_DIR
        self.zotero_dir: Path | None = Path(destino) if destino is not None else None
        self.tipos_itens = tuple(tipos_itens) if tipos_itens is not None else TIPOS_ACADEMICOS_PADRAO
        self.entradas: list[EntradaZotero] = []
        self._por_doi: dict[str, EntradaZotero] = {}
        self._por_titulo_norm: dict[str, EntradaZotero] = {}
        self._carregado: bool = False
        if carregar_ao_iniciar and self.zotero_dir is not None:
            self.carregar()

    def carregar(self) -> int:
        """Lê o `zotero.sqlite` via cópia temporária em modo `ro` e indexa os itens."""
        if self.zotero_dir is None:
            logger.warning("Diretório do Zotero não configurado.")
            self.entradas = []
            self._por_doi.clear()
            self._por_titulo_norm.clear()
            self._carregado = True
            return 0
        zotero_dir = self.zotero_dir
        db_origem = zotero_dir / "zotero.sqlite"
        if not db_origem.exists():
            logger.warning(f"Catálogo Zotero não encontrado em: {db_origem}")
            self.entradas = []
            self._por_doi.clear()
            self._por_titulo_norm.clear()
            self._carregado = True
            return 0

        entradas_carregadas: list[EntradaZotero] = []
        placeholders_tipos = ", ".join("?" for _ in self.tipos_itens)

        with tempfile.TemporaryDirectory(prefix="zotero_cat_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            db_copia = tmp_path / "zotero_snapshot.sqlite"
            shutil.copy2(db_origem, db_copia)
            for sufixo in ("-wal", "-shm"):
                extra = Path(f"{db_origem}{sufixo}")
                if extra.exists():
                    shutil.copy2(extra, Path(f"{db_copia}{sufixo}"))

            uri = f"{db_copia.as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
            conn.row_factory = sqlite3.Row

            try:
                query_itens = f"""
                    SELECT
                        i.itemID,
                        i.key,
                        it.typeName,
                        i.dateAdded AS date_added,
                        GROUP_CONCAT(DISTINCT CASE WHEN f.fieldName = 'title' THEN idv.value END) AS title,
                        GROUP_CONCAT(DISTINCT CASE WHEN f.fieldName = 'date' THEN idv.value END) AS date_val,
                        GROUP_CONCAT(DISTINCT CASE WHEN f.fieldName = 'DOI' THEN idv.value END) AS doi,
                        GROUP_CONCAT(DISTINCT CASE WHEN f.fieldName = 'url' THEN idv.value END) AS url
                    FROM items i
                    JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
                    LEFT JOIN itemData id ON id.itemID = i.itemID
                    LEFT JOIN fields f ON f.fieldID = id.fieldID
                    LEFT JOIN itemDataValues idv ON idv.valueID = id.valueID
                    WHERE it.typeName IN ({placeholders_tipos})
                      AND i.itemID NOT IN (SELECT itemID FROM deletedItems)
                    GROUP BY i.itemID
                    ORDER BY i.itemID DESC
                """
                rows = conn.execute(query_itens, self.tipos_itens).fetchall()

                for row in rows:
                    titulo = (row["title"] or "").strip()
                    if not titulo:
                        continue

                    autores_rows = conn.execute(
                        """
                        SELECT c.firstName, c.lastName
                        FROM itemCreators ic
                        JOIN creators c ON c.creatorID = ic.creatorID
                        WHERE ic.itemID = ?
                        ORDER BY ic.orderIndex
                        """,
                        (row["itemID"],),
                    ).fetchall()
                    autores = [
                        f"{(a['firstName'] or '').strip()} {(a['lastName'] or '').strip()}".strip()
                        for a in autores_rows
                        if f"{(a['firstName'] or '').strip()} {(a['lastName'] or '').strip()}".strip()
                    ]

                    anexos_rows = conn.execute(
                        """
                        SELECT i_att.key AS att_key, ia.linkMode, ia.contentType, ia.path
                        FROM itemAttachments ia
                        JOIN items i_att ON i_att.itemID = ia.itemID
                        WHERE ia.parentItemID = ?
                          AND LOWER(COALESCE(ia.contentType, '')) = 'application/pdf'
                          AND i_att.itemID NOT IN (SELECT itemID FROM deletedItems)
                        ORDER BY i_att.itemID ASC
                        """,
                        (row["itemID"],),
                    ).fetchall()

                    anexos_pdf: list[AnexoPdfZotero] = []
                    for att in anexos_rows:
                        att_key = att["att_key"]
                        link_mode = int(att["linkMode"] or 1)
                        nome_ficheiro, caminho_local, existe = _resolver_caminho_pdf(
                            zotero_dir=zotero_dir,
                            att_key=att_key,
                            link_mode=link_mode,
                            raw_path=att["path"],
                        )
                        anexos_pdf.append(
                            AnexoPdfZotero(
                                att_key=att_key,
                                titulo_ficheiro=nome_ficheiro,
                                uri_pdf=f"zotero://open-pdf/library/items/{att_key}",
                                caminho_local=caminho_local,
                                existe_localmente=existe,
                                link_mode=link_mode,
                            )
                        )

                    snapshots_rows = conn.execute(
                        """
                        SELECT i_att.key AS att_key, ia.linkMode, ia.contentType, ia.path
                        FROM itemAttachments ia
                        JOIN items i_att ON i_att.itemID = ia.itemID
                        WHERE ia.parentItemID = ?
                          AND LOWER(COALESCE(ia.contentType, '')) = 'text/html'
                          AND ia.linkMode IN (0, 1, 2)
                          AND i_att.itemID NOT IN (SELECT itemID FROM deletedItems)
                        ORDER BY i_att.itemID ASC
                        """,
                        (row["itemID"],),
                    ).fetchall()

                    anexos_snapshot: list[AnexoSnapshotZotero] = []
                    for att in snapshots_rows:
                        att_key = att["att_key"]
                        link_mode = int(att["linkMode"] if att["linkMode"] is not None else 1)
                        nome_ficheiro, caminho_local, existe = _resolver_caminho_snapshot(
                            zotero_dir=zotero_dir,
                            att_key=att_key,
                            link_mode=link_mode,
                            raw_path=att["path"],
                        )
                        anexos_snapshot.append(
                            AnexoSnapshotZotero(
                                att_key=att_key,
                                titulo_ficheiro=nome_ficheiro,
                                uri_zotero=f"zotero://select/library/items/{att_key}",
                                caminho_local=caminho_local,
                                existe_localmente=existe,
                                link_mode=link_mode,
                            )
                        )

                    url_item = _normalizar_url_web(row["url"])
                    if not url_item:
                        links_rows = conn.execute(
                            """
                            SELECT
                                ia.path,
                                MAX(CASE WHEN f.fieldName = 'url' THEN idv.value END) AS url_val
                            FROM itemAttachments ia
                            JOIN items i_att ON i_att.itemID = ia.itemID
                            LEFT JOIN itemData id ON id.itemID = ia.itemID
                            LEFT JOIN fields f ON f.fieldID = id.fieldID
                            LEFT JOIN itemDataValues idv ON idv.valueID = id.valueID
                            WHERE ia.parentItemID = ?
                              AND ia.linkMode = 3
                              AND i_att.itemID NOT IN (SELECT itemID FROM deletedItems)
                            GROUP BY i_att.itemID
                            ORDER BY i_att.itemID ASC
                            """,
                            (row["itemID"],),
                        ).fetchall()
                        for link_row in links_rows:
                            candidato_url = _normalizar_url_web(link_row["url_val"]) or _normalizar_url_web(link_row["path"])
                            if candidato_url:
                                url_item = candidato_url
                                break

                    entradas_carregadas.append(
                        EntradaZotero(
                            item_id=int(row["itemID"]),
                            key=row["key"],
                            item_type=row["typeName"],
                            titulo=titulo,
                            autores=autores,
                            data=_limpar_data_zotero(row["date_val"]),
                            doi=_normalizar_doi(row["doi"] or ""),
                            url=url_item,
                            anexos_pdf=anexos_pdf,
                            anexos_snapshot=anexos_snapshot,
                            data_adicao=str(row["date_added"] or "").strip(),
                        )
                    )
            finally:
                conn.close()

        self.entradas = entradas_carregadas
        self._por_doi.clear()
        self._por_titulo_norm.clear()

        for entrada in self.entradas:
            if entrada.doi and entrada.doi not in self._por_doi:
                self._por_doi[entrada.doi] = entrada
            tit_norm = _normalizar_texto(entrada.titulo)
            if tit_norm and tit_norm not in self._por_titulo_norm:
                self._por_titulo_norm[tit_norm] = entrada

        self._carregado = True
        logger.info(f"Catálogo Zotero carregado: {len(self.entradas)} itens.")
        return len(self.entradas)

    def _garantir_carregado(self) -> None:
        if not self._carregado:
            self.carregar()

    def buscar_por_doi(self, doi: str) -> Optional[EntradaZotero]:
        self._garantir_carregado()
        chave = _normalizar_doi(doi)
        if not chave:
            return None
        return self._por_doi.get(chave)

    def corresponder(
        self,
        titulo: str,
        autores: Optional[list[str]] = None,
        doi: Optional[str] = None,
        limiar_similaridade: float = 90.0,
    ) -> Optional[tuple[EntradaZotero, float]]:
        """
        Procura correspondência por DOI exato, título normalizado exato ou similaridade fuzzy
        mais rigorosa (evitando falsos positivos de `token_set_ratio` em títulos parecidos).
        """
        self._garantir_carregado()

        if doi:
            match_doi = self.buscar_por_doi(doi)
            if match_doi:
                return match_doi, 100.0

        tit_norm = _normalizar_texto(titulo)
        if not tit_norm or not self.entradas:
            return None

        if tit_norm in self._por_titulo_norm:
            return self._por_titulo_norm[tit_norm], 100.0

        apelidos_alvo = {
            _normalizar_texto(autor).split()[-1]
            for autor in (autores or [])
            if _normalizar_texto(autor).split()
        }

        melhor_entrada: Optional[EntradaZotero] = None
        melhor_pontuacao = 0.0

        for entrada in self.entradas:
            cand_norm = _normalizar_texto(entrada.titulo)
            if not cand_norm:
                continue

            # Evita comparar títulos demasiado curtos/genéricos sem correspondência forte
            if len(tit_norm) < 6 or len(cand_norm) < 6:
                continue

            base_score = float(
                max(
                    fuzz.token_sort_ratio(tit_norm, cand_norm),
                    fuzz.WRatio(tit_norm, cand_norm) * 0.95,
                )
            )

            tem_autor_comum = False
            if apelidos_alvo and entrada.autores:
                apelidos_cand = {
                    _normalizar_texto(autor).split()[-1]
                    for autor in entrada.autores
                    if _normalizar_texto(autor).split()
                }
                if apelidos_alvo & apelidos_cand:
                    tem_autor_comum = True
                    base_score = min(100.0, base_score + 5.0)

            # Se temos autores citados mas nenhum apelido bate certo, penaliza para não trocar papers
            if apelidos_alvo and entrada.autores and not tem_autor_comum and base_score < 97.0:
                base_score -= 12.0

            if base_score > melhor_pontuacao:
                melhor_pontuacao = base_score
                melhor_entrada = entrada

        if melhor_entrada and melhor_pontuacao >= limiar_similaridade:
            return melhor_entrada, round(melhor_pontuacao, 1)

        return None

    def exportar_resumo_json(self, destino: Path | str) -> Path:
        """Exporta um resumo legível do catálogo (útil para inspeção/diagnóstico)."""
        self._garantir_carregado()
        caminho = Path(destino)
        caminho.parent.mkdir(parents=True, exist_ok=True)
        payload = [
            {
                **asdict(entrada),
                "uri_pdf_principal": entrada.uri_pdf_principal,
                "caminho_pdf_principal": entrada.caminho_pdf_principal,
                "uri_snapshot_principal": entrada.uri_snapshot_principal,
                "caminho_snapshot_principal": entrada.caminho_snapshot_principal,
            }
            for entrada in self.entradas
        ]
        caminho.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return caminho