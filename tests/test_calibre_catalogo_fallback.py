#tests/test_calibre_catalogo_fallback.py
import json
from pathlib import Path

import pytest

from calibre_catalogo import obter_catalogo_calibre


def _escrever_snapshot(
    caminho: Path,
    gerado_em: float,
    livros: list[dict],
) -> None:
    payload = {
        "gerado_em": gerado_em,
        "livros": livros,
    }
    caminho.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _payload_calibredb_exemplo() -> str:
    return json.dumps(
        [
            {
                "id": 10,
                "title": "The Society of Mind",
                "authors": "Minsky, Marvin & Papert, Seymour",
                "formats": [
                    r"D:\Biblioteca de Calibre\Marvin Minsky\The Society of Mind (10)\book.epub",
                    "PDF",
                ],
            }
        ],
        ensure_ascii=False,
    )


def test_usa_snapshot_valido_sem_chamar_calibredb(tmp_path: Path):
    snap = tmp_path / "catalogo.json"
    _escrever_snapshot(
        snap,
        gerado_em=1000.0,
        livros=[
            {
                "book_id": 1,
                "titulo": "Flashes of Creation",
                "autores": ["Paul Halpern"],
                "ficheiros": [],
                "formatos": ["EPUB"],
                "biblioteca_url_nome": "",
            }
        ],
    )

    def runner_nao_deve_correr(_cmd: list[str]) -> str:
        raise AssertionError("calibredb nao deveria ser executado com snapshot valido")

    cat = obter_catalogo_calibre(
        snapshot_path=snap,
        ttl_segundos=3600,
        biblioteca_url_nome="Biblioteca_Principal",
        runner=runner_nao_deve_correr,
        agora=2500.0,
    )

    assert len(cat.livros) == 1
    assert cat.livros[0].book_id == 1
    assert cat.livros[0].biblioteca_url_nome == "Biblioteca_Principal"


def test_atualiza_snapshot_quando_ttl_expira_ou_forcar_atualizacao(tmp_path: Path):
    snap = tmp_path / "subpasta" / "catalogo.json"
    snap.parent.mkdir(parents=True, exist_ok=True)
    _escrever_snapshot(
        snap,
        gerado_em=1000.0,
        livros=[
            {
                "book_id": 1,
                "titulo": "Livro Antigo",
                "autores": ["Autor Antigo"],
            }
        ],
    )

    chamadas: list[list[str]] = []

    def runner_ok(cmd: list[str]) -> str:
        chamadas.append(cmd)
        return _payload_calibredb_exemplo()

    # Expirado (5000 - 1000 == 4000 >= 3600)
    cat = obter_catalogo_calibre(
        snapshot_path=snap,
        ttl_segundos=3600,
        biblioteca_url_nome="MinhaBib",
        biblioteca_path=r"D:\MinhaBib",
        runner=runner_ok,
        agora=5000.0,
    )

    assert len(chamadas) == 1
    assert "--with-library" in chamadas[0]
    assert len(cat.livros) == 1
    assert cat.livros[0].book_id == 10
    assert cat.livros[0].autores == ["Minsky, Marvin", "Papert, Seymour"]
    assert cat.livros[0].formatos == ["EPUB", "PDF"]

    # Mesmo dentro do TTL, forcar_atualizacao=True volta a chamar o runner
    obter_catalogo_calibre(
        snapshot_path=snap,
        ttl_segundos=3600,
        forcar_atualizacao=True,
        runner=runner_ok,
        agora=5100.0,
    )
    assert len(chamadas) == 2

    dados_gravados = json.loads(snap.read_text(encoding="utf-8"))
    assert dados_gravados["gerado_em"] == 5100.0
    assert dados_gravados["livros"][0]["book_id"] == 10


def test_snapshot_corrompido_faz_fallback_para_calibredb(tmp_path: Path):
    snap = tmp_path / "catalogo_invalido.json"
    snap.write_text("{json corrompido", encoding="utf-8")

    cat = obter_catalogo_calibre(
        snapshot_path=snap,
        ttl_segundos=86400,
        runner=lambda _cmd: _payload_calibredb_exemplo(),
        agora=1234.0,
    )

    assert len(cat.livros) == 1
    assert cat.livros[0].titulo == "The Society of Mind"
    assert json.loads(snap.read_text(encoding="utf-8"))["gerado_em"] == 1234.0


@pytest.mark.parametrize(
    "mensagem_erro",
    [
        "Falha ao executar calibredb (codigo 1): calibre-server esta em execucao",
        "Falha ao executar calibredb (codigo 1): Feche o calibre.exe antes de continuar",
        "Falha ao executar calibredb (codigo 1): Biblioteca Calibre aberta noutro processo",
        "Falha ao executar calibredb (codigo 1): Outro programa Calibre esta a usar a biblioteca",
    ],
)
def test_fallback_para_snapshot_expirado_em_bloqueio_concorrencia(
    tmp_path: Path,
    mensagem_erro: str,
):
    snap = tmp_path / "catalogo.json"
    _escrever_snapshot(
        snap,
        gerado_em=100.0,
        livros=[
            {
                "book_id": 7,
                "titulo": "Snapshot em Cache",
                "autores": ["Autor Cache"],
            }
        ],
    )

    def runner_bloqueado(_cmd: list[str]) -> str:
        raise RuntimeError(mensagem_erro)

    cat = obter_catalogo_calibre(
        snapshot_path=snap,
        ttl_segundos=60,
        runner=runner_bloqueado,
        agora=9999.0,
    )

    assert len(cat.livros) == 1
    assert cat.livros[0].book_id == 7
    assert cat.livros[0].titulo == "Snapshot em Cache"


def test_propaga_erro_se_nao_houver_snapshot_ou_erro_nao_for_bloqueio(tmp_path: Path):
    snap_inexistente = tmp_path / "nao_existe.json"

    def runner_bloqueado(_cmd: list[str]) -> str:
        raise RuntimeError("Erro: calibre.exe em execucao")

    with pytest.raises(RuntimeError, match="calibre.exe"):
        obter_catalogo_calibre(
            snapshot_path=snap_inexistente,
            runner=runner_bloqueado,
        )

    snap_existente = tmp_path / "catalogo.json"
    _escrever_snapshot(
        snap_existente,
        gerado_em=100.0,
        livros=[{"book_id": 1, "titulo": "Livro", "autores": []}],
    )

    def runner_outro_erro(_cmd: list[str]) -> str:
        raise RuntimeError("Erro fatal: pasta da biblioteca nao encontrada")

    with pytest.raises(RuntimeError, match="pasta da biblioteca"):
        obter_catalogo_calibre(
            snapshot_path=snap_existente,
            ttl_segundos=60,
            runner=runner_outro_erro,
            agora=9999.0,
        )