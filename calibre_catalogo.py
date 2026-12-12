from __future__ import annotations

import json
import os
import re
import subprocess
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal

EstadoMatch = Literal["encontrado", "ambiguo", "nao_encontrado"]

try:
    from config import BIBLIOTECA_CALIBRE_PADRAO
except ImportError:
    BIBLIOTECA_CALIBRE_PADRAO = None


def _resolver_biblioteca_path(biblioteca_path: str | Path | None) -> Path | None:
    if biblioteca_path is not None:
        return Path(biblioteca_path)
    if BIBLIOTECA_CALIBRE_PADRAO is not None:
        return Path(BIBLIOTECA_CALIBRE_PADRAO.caminho)
    return None
    
MAX_CANDIDATOS_SUBTITULO_PADRAO = 3


import hashlib


def _slug_biblioteca(valor: str) -> str:
    """Gera um sufixo legível e seguro para nomes de ficheiro a partir de nome ou caminho."""
    norm = _normalizar_texto(valor)
    return norm.replace(" ", "_")[:32] if norm else "biblioteca"


def resolver_caminho_catalogo_cache(
    biblioteca_path: str | Path,
    nome_biblioteca: str = "",
    cache_dir: str | Path | None = None,
) -> Path:
    """Resolve `<cache_dir>/catalogo_<slug>_<hash>.json` para a biblioteca indicada."""
    base_cache = Path(cache_dir) if cache_dir is not None else Path(".cache")
    caminho_str = str(Path(biblioteca_path)).strip().lower()
    digest = hashlib.sha1(caminho_str.encode("utf-8")).hexdigest()[:8]
    etiqueta = nome_biblioteca.strip() or Path(biblioteca_path).name or str(biblioteca_path)
    slug = _slug_biblioteca(etiqueta)
    return base_cache / f"catalogo_{slug}_{digest}.json"


@dataclass
class LivroCalibre:
    book_id: int
    titulo: str
    autores: list[str] = field(default_factory=list)
    ficheiros: list[str] = field(default_factory=list)
    formatos: list[str] = field(default_factory=list)
    biblioteca_url_nome: str = ""
    adicionado_em: str | None = None

    def __post_init__(self) -> None:
        if not self.formatos and self.ficheiros:
            exts: list[str] = []
            for f in self.ficheiros:
                ext = Path(f).suffix.lstrip(".").upper()
                if ext and ext not in exts:
                    exts.append(ext)
            self.formatos = exts

    def caminho_ficheiro(self, formato_preferido: str | None = None) -> Path | None:
        if not self.ficheiros:
            return None
        if formato_preferido:
            alvo = formato_preferido.lstrip(".").lower()
            for f in self.ficheiros:
                if Path(f).suffix.lstrip(".").lower() == alvo:
                    return Path(f)
        return Path(self.ficheiros[0])

    def abrir_ficheiro(
        self,
        formato_preferido: str | None = None,
        viewer_exe: str | Path | None = None,
    ) -> bool:
        alvo = self.caminho_ficheiro(formato_preferido=formato_preferido)
        if alvo is None or not alvo.exists():
            return False
        if viewer_exe is not None:
            subprocess.Popen([str(viewer_exe), str(alvo)])
            return True
        if hasattr(os, "startfile"):
            os.startfile(str(alvo))
            return True
        return False

    def abrir_pasta(self) -> bool:
        alvo = self.caminho_ficheiro()
        if alvo is None:
            return False
        pasta = alvo.parent
        if not pasta.exists():
            return False
        if hasattr(os, "startfile"):
            os.startfile(str(pasta))
            return True
        return False

    def url_mostrar(self) -> str:
        return f"calibre://show-book/{self.biblioteca_url_nome}/{self.book_id}"

    def url_abrir(self, formato_preferido: str | None = None) -> str | None:
        formatos_lower = [f.lower() for f in self.formatos]
        if formato_preferido and formato_preferido.lower() in formatos_lower:
            fmt = formato_preferido.lower()
        elif formatos_lower:
            fmt = formatos_lower[0]
        else:
            return None
        return f"calibre://view-book/{self.biblioteca_url_nome}/{self.book_id}/{fmt}"
    def abrir_ficheiro_com_motivo(
        self,
        formato_preferido: str | None = None,
        viewer_exe: str | Path | None = None,
    ) -> tuple[bool, str]:
        alvo = self.caminho_ficheiro(formato_preferido=formato_preferido)
        if alvo is None:
            return False, "Este livro não tem ficheiros associados no catálogo do Calibre."
        try:
            existe = alvo.exists()
        except OSError as exc:
            return False, (
                f"Não foi possível aceder ao disco/caminho do livro ({alvo}): {exc}. "
                "Verifique se o disco da biblioteca está ligado."
            )
        if not existe:
            return False, (
                f"Ficheiro não encontrado em '{alvo}'. "
                "O disco ou a pasta da biblioteca pode estar desligado ou o ficheiro foi movido."
            )
        if self.abrir_ficheiro(formato_preferido=formato_preferido, viewer_exe=viewer_exe):
            return True, f"A abrir '{alvo.name}'."
        return False, "Abertura de ficheiros não suportada neste sistema operativo."


@dataclass
class ResultadoLivro:
    titulo_citado: str
    autores_citados: list[str]
    estado: EstadoMatch
    livro: LivroCalibre | None = None
    candidatos: list[LivroCalibre] = field(default_factory=list)
    outros_livros_autor: list[LivroCalibre] = field(default_factory=list)


@dataclass
class ResultadoAutor:
    nome_citado: str
    encontrado: bool
    livros: list[LivroCalibre] = field(default_factory=list)


def _normalizar_texto(texto: str) -> str:
    """Minusculas, sem acentos, sem pontuacao extra e espacos colapsados."""
    nfkd = unicodedata.normalize("NFKD", texto)
    sem_acentos = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    limpo = re.sub(r"[^a-z0-9\s]", " ", sem_acentos.lower())
    return " ".join(limpo.split())


def _extrair_titulo_principal(titulo: str) -> str:
    """Devolve a chave normalizada antes de ':' quando existir subtitulo."""
    if ":" not in titulo:
        return ""
    principal = titulo.split(":", 1)[0].strip()
    return _normalizar_texto(principal)


def _normalizar_autor(autor: str) -> str:
    """Converte 'Sobrenome, Nome' (com uma virgula) para 'Nome Sobrenome' e normaliza."""
    raw = autor.strip()
    if raw.count(",") == 1:
        apelido, nome = [parte.strip() for parte in raw.split(",", 1)]
        if nome and apelido:
            raw = f"{nome} {apelido}"
    return _normalizar_texto(raw)


def _separar_autores_calibre(autores_raw: str | list[str]) -> list[str]:
    """Lida com strings do Calibre (separadas por ' & ') ou listas estruturadas."""
    if isinstance(autores_raw, list):
        return [a.strip() for a in autores_raw if a and a.strip()]
    if not autores_raw or not autores_raw.strip():
        return []
    partes = re.split(r"\s+&\s+", autores_raw.strip())
    return [p.strip() for p in partes if p.strip()]


def _extrair_ficheiros_e_formatos(
    formats_raw: object,
) -> tuple[list[str], list[str]]:
    """Separa caminhos de ficheiros e extensoes a partir do campo `formats` do Calibre."""
    if not isinstance(formats_raw, list):
        return [], []
    ficheiros: list[str] = []
    formatos: list[str] = []
    for item in formats_raw:
        valor = str(item or "").strip()
        if not valor:
            continue
        if "/" in valor or "\\" in valor or Path(valor).suffix:
            ficheiros.append(valor)
            ext = Path(valor).suffix.lstrip(".").upper()
            if ext and ext not in formatos:
                formatos.append(ext)
        else:
            ext = valor.lstrip(".").upper()
            if ext and ext not in formatos:
                formatos.append(ext)
    return ficheiros, formatos


def _default_runner(args: list[str]) -> str:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
        )
        return proc.stdout
    except subprocess.CalledProcessError as exc:
        detalhe = (exc.stderr or "").strip()
        msg = f"Falha ao executar {' '.join(args)} (codigo {exc.returncode})"
        if detalhe:
            msg = f"{msg}: {detalhe}"
        raise RuntimeError(msg) from exc
        



def ler_livros_calibredb(
    biblioteca_url_nome: str = "",
    biblioteca_path: str | Path | None = None,
    runner: Callable[[list[str]], str] | None = None,
) -> list[LivroCalibre]:
    
    """Executa `calibredb list --for-machine` e devolve os livros."""
    biblioteca_path = _resolver_biblioteca_path(biblioteca_path)
    cmd = [
        "calibredb",
        "list",
        "--for-machine",
        "--fields",
        "id,title,authors,formats,timestamp",
    ]
    if biblioteca_path is not None:
        cmd.extend(["--with-library", str(biblioteca_path)])

    raw_json = (_default_runner if runner is None else runner)(cmd)
    dados = json.loads(raw_json)
    livros: list[LivroCalibre] = []
    for item in dados:
        autores = _separar_autores_calibre(item.get("authors", ""))
        ficheiros, formatos = _extrair_ficheiros_e_formatos(item.get("formats"))
        adicionado_raw = str(item.get("timestamp") or "").strip()
        livros.append(
            LivroCalibre(
                book_id=int(item["id"]),
                titulo=str(item.get("title") or "").strip(),
                autores=autores,
                ficheiros=ficheiros,
                formatos=formatos,
                biblioteca_url_nome=biblioteca_url_nome,
                adicionado_em=adicionado_raw or None,
            )
        )
    return livros


class CatalogoCalibre:
    """Indices em memoria para consulta rapida de livros e autores."""

    def __init__(self, livros: list[LivroCalibre]):
        self.livros = livros
        self._por_titulo: dict[str, list[LivroCalibre]] = {}
        self._por_titulo_sem_subtitulo: dict[str, list[LivroCalibre]] = {}
        self._por_autor: dict[str, list[LivroCalibre]] = {}

        for livro in livros:
            t_key = _normalizar_texto(livro.titulo)
            if t_key:
                self._por_titulo.setdefault(t_key, []).append(livro)

            prefixo_key = _extrair_titulo_principal(livro.titulo)
            if prefixo_key and prefixo_key != t_key:
                bucket = self._por_titulo_sem_subtitulo.setdefault(prefixo_key, [])
                if livro not in bucket:
                    bucket.append(livro)

            for autor in livro.autores:
                a_key = _normalizar_autor(autor)
                if a_key:
                    self._por_autor.setdefault(a_key, []).append(livro)

    def consultar_autor(self, nome: str) -> ResultadoAutor:
        chave = _normalizar_autor(nome)
        livros = list(self._por_autor.get(chave, []))
        return ResultadoAutor(
            nome_citado=nome,
            encontrado=bool(livros),
            livros=livros,
        )

    def consultar_obra(
        self,
        titulo: str,
        autores: list[str] | None = None,
        max_candidatos_subtitulo: int = MAX_CANDIDATOS_SUBTITULO_PADRAO,
    ) -> ResultadoLivro:
        autores_citados = list(autores or [])
        outros_livros: list[LivroCalibre] = []
        ids_vistos: set[int] = set()

        for autor in autores_citados:
            for lv in self.consultar_autor(autor).livros:
                if lv.book_id not in ids_vistos:
                    ids_vistos.add(lv.book_id)
                    outros_livros.append(lv)

        autores_norm = {_normalizar_autor(a) for a in autores_citados if _normalizar_autor(a)}

        t_key = _normalizar_texto(titulo)
        candidatos = list(self._por_titulo.get(t_key, []))

        if candidatos:
            if len(candidatos) == 1:
                return ResultadoLivro(
                    titulo_citado=titulo,
                    autores_citados=autores_citados,
                    estado="encontrado",
                    livro=candidatos[0],
                    candidatos=candidatos,
                    outros_livros_autor=outros_livros,
                )

            if autores_norm:
                filtrados = [
                    lv
                    for lv in candidatos
                    if any(_normalizar_autor(a) in autores_norm for a in lv.autores)
                ]
                if len(filtrados) == 1:
                    return ResultadoLivro(
                        titulo_citado=titulo,
                        autores_citados=autores_citados,
                        estado="encontrado",
                        livro=filtrados[0],
                        candidatos=candidatos,
                        outros_livros_autor=outros_livros,
                    )

            return ResultadoLivro(
                titulo_citado=titulo,
                autores_citados=autores_citados,
                estado="ambiguo",
                livro=None,
                candidatos=candidatos,
                outros_livros_autor=outros_livros,
            )

        # Fallback por titulo principal (sem subtitulo), limitado a max_candidatos_subtitulo
        chaves_prefixo: list[str] = []
        prefixo_citado = _extrair_titulo_principal(titulo)
        if prefixo_citado:
            chaves_prefixo.append(prefixo_citado)
        if t_key and t_key not in chaves_prefixo:
            chaves_prefixo.append(t_key)

        candidatos_sub: list[LivroCalibre] = []
        ids_sub: set[int] = set()
        for chave in chaves_prefixo:
            for lv in self._por_titulo_sem_subtitulo.get(chave, []):
                if lv.book_id not in ids_sub:
                    ids_sub.add(lv.book_id)
                    candidatos_sub.append(lv)

        if 0 < len(candidatos_sub) <= max_candidatos_subtitulo:
            if len(candidatos_sub) == 1:
                return ResultadoLivro(
                    titulo_citado=titulo,
                    autores_citados=autores_citados,
                    estado="encontrado",
                    livro=candidatos_sub[0],
                    candidatos=candidatos_sub,
                    outros_livros_autor=outros_livros,
                )

            if autores_norm:
                filtrados_sub = [
                    lv
                    for lv in candidatos_sub
                    if any(_normalizar_autor(a) in autores_norm for a in lv.autores)
                ]
                if len(filtrados_sub) == 1:
                    return ResultadoLivro(
                        titulo_citado=titulo,
                        autores_citados=autores_citados,
                        estado="encontrado",
                        livro=filtrados_sub[0],
                        candidatos=candidatos_sub,
                        outros_livros_autor=outros_livros,
                    )

            return ResultadoLivro(
                titulo_citado=titulo,
                autores_citados=autores_citados,
                estado="ambiguo",
                livro=None,
                candidatos=candidatos_sub,
                outros_livros_autor=outros_livros,
            )

        return ResultadoLivro(
            titulo_citado=titulo,
            autores_citados=autores_citados,
            estado="nao_encontrado",
            livro=None,
            candidatos=[],
            outros_livros_autor=outros_livros,
        )


def _carregar_livros_de_snapshot(
    caminho: Path,
    biblioteca_url_nome: str,
) -> tuple[float, list[LivroCalibre]] | None:
    try:
        payload = json.loads(caminho.read_text(encoding="utf-8"))
        gerado_em = float(payload.get("gerado_em", 0.0))
        if not isinstance(payload.get("livros"), list):
            return None
        
        livros = [
            LivroCalibre(
                book_id=int(item["book_id"]),
                titulo=str(item["titulo"]),
                autores=list(item.get("autores") or []),
                ficheiros=list(item.get("ficheiros") or []),
                formatos=list(item.get("formatos") or []),
                biblioteca_url_nome=str(
                    item.get("biblioteca_url_nome") or biblioteca_url_nome
                ),
                adicionado_em=(
                    str(item["adicionado_em"]).strip()
                    if item.get("adicionado_em")
                    else None
                ),
            )
            
            for item in payload["livros"]
        ]
        return gerado_em, livros
    except (OSError, ValueError, KeyError, TypeError):
        return None


def obter_catalogo_calibre(
    snapshot_path: str | Path,
    ttl_segundos: int = 86400,
    forcar_atualizacao: bool = False,
    biblioteca_url_nome: str = "",
    biblioteca_path: str | Path | None = None,
    runner: Callable[[list[str]], str] | None = None,
    agora: float | None = None,
) -> CatalogoCalibre:
    """Carrega o catalogo do snapshot local se valido; caso contrario, le do Calibre e atualiza."""
    caminho = Path(snapshot_path)
    biblioteca_path = _resolver_biblioteca_path(biblioteca_path)
    instante = time.time() if agora is None else agora
    snapshot_existente = (
        _carregar_livros_de_snapshot(caminho, biblioteca_url_nome)
        if caminho.exists()
        else None
    )

    if not forcar_atualizacao and snapshot_existente is not None:
        gerado_em, livros_cache = snapshot_existente
        if (instante - gerado_em) < ttl_segundos:
            return CatalogoCalibre(livros_cache)

    try:
        livros = ler_livros_calibredb(
            biblioteca_url_nome=biblioteca_url_nome,
            biblioteca_path=biblioteca_path,
            runner=runner,
        )
    except RuntimeError as exc:
        texto_erro = str(exc).lower()
        bloqueio_concorrencia = (
            "calibre-server" in texto_erro
            or "calibre.exe" in texto_erro
            or "biblioteca calibre aberta" in texto_erro
            or "outro programa calibre" in texto_erro
        )
        if bloqueio_concorrencia and snapshot_existente is not None:
            _, livros_cache = snapshot_existente
            return CatalogoCalibre(livros_cache)
        raise

    caminho.parent.mkdir(parents=True, exist_ok=True)
    serializado = {
        "gerado_em": instante,
        "livros": [
            {
                "book_id": lv.book_id,
                "titulo": lv.titulo,
                "autores": lv.autores,
                "ficheiros": lv.ficheiros,
                "formatos": lv.formatos,
                "biblioteca_url_nome": lv.biblioteca_url_nome,
            }
            for lv in livros
        ],
    }
    caminho.write_text(
        json.dumps(serializado, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return CatalogoCalibre(livros)