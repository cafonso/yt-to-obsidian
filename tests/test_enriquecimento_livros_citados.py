from types import SimpleNamespace

from calibre_catalogo import CatalogoCalibre, LivroCalibre
from calibre_enriquecimento import enriquecer_livros_citados


def _catalogo_exemplo() -> CatalogoCalibre:
    livros = [
        LivroCalibre(
            book_id=1,
            titulo="Flashes of Creation",
            autores=["Paul Halpern"],
        ),
        LivroCalibre(
            book_id=2,
            titulo="Synchronicity",
            autores=["Paul Halpern"],
        ),
        LivroCalibre(
            book_id=3,
            titulo="Fundamentos de Sistemas: Teoria e Pratica",
            autores=["Ana Silva"],
        ),
        LivroCalibre(
            book_id=4,
            titulo="Fundamentos de Sistemas: Edicao Avancada",
            autores=["Bruno Costa"],
        ),
        LivroCalibre(
            book_id=5,
            titulo="Obra Homonima",
            autores=["Autor Um"],
        ),
        LivroCalibre(
            book_id=6,
            titulo="Obra Homonima",
            autores=["Autor Dois"],
        ),
    ]
    return CatalogoCalibre(livros)


def test_filtra_apenas_livros_e_usa_pessoa_como_autor():
    cat = _catalogo_exemplo()
    obras = [
        {"tipo": "Filme", "titulo": "Interstellar"},
        {"tipo": "Livro", "titulo": "Flashes of Creation"},
    ]
    pessoas = [{"nome": "Paul Halpern"}]

    res = enriquecer_livros_citados(cat, obras, pessoas)

    assert len(res) == 1
    assert res[0].estado == "encontrado"
    assert res[0].livro is not None
    assert res[0].livro.book_id == 1
    assert [lv.book_id for lv in res[0].outros_livros_autor] == [2]


def test_ignora_tipos_nao_livro_e_titulos_vazios():
    cat = _catalogo_exemplo()
    obras = [
        {"tipo": None, "titulo": "Flashes of Creation"},
        {"tipo": "artigo", "titulo": "Synchronicity"},
        {"tipo": " livro ", "titulo": "   "},
        {"tipo": "LIVRO", "nome": ""},
        {"tipo": "LIVRO", "nome": "Synchronicity"},
    ]

    res = enriquecer_livros_citados(cat, obras)

    assert len(res) == 1
    assert res[0].titulo_citado == "Synchronicity"
    assert res[0].estado == "encontrado"
    assert res[0].livro is not None
    assert res[0].livro.book_id == 2
    assert res[0].outros_livros_autor == []


def test_suporta_objetos_e_deduplica_autores_por_casefold():
    cat = _catalogo_exemplo()
    obras = [
        SimpleNamespace(
            tipo="Livro",
            titulo="Flashes of Creation",
            autores=["  paul halpern  ", "", "Paul Halpern"],
        )
    ]
    pessoas = [
        SimpleNamespace(nome="PAUL HALPERN"),
        SimpleNamespace(nome="Pessoa Inexistente No Catalogo"),
        SimpleNamespace(nome="   "),
    ]

    res = enriquecer_livros_citados(cat, obras, pessoas)

    assert len(res) == 1
    assert res[0].autores_citados == ["paul halpern"]
    assert res[0].estado == "encontrado"
    assert res[0].livro is not None
    assert res[0].livro.book_id == 1
    assert [lv.book_id for lv in res[0].outros_livros_autor] == [2]


def test_aceita_campo_autor_singular_e_pessoas_none():
    cat = _catalogo_exemplo()
    obras = [
        {"tipo": "Livro", "titulo": "Synchronicity", "autor": "Paul Halpern"},
        {"tipo": "Livro", "titulo": "Synchronicity", "autor": "   "},
    ]

    res = enriquecer_livros_citados(cat, obras, pessoas_mencionadas=None)

    assert len(res) == 2
    assert res[0].autores_citados == ["Paul Halpern"]
    assert res[0].estado == "encontrado"
    assert res[0].livro is not None
    assert res[0].livro.book_id == 2

    assert res[1].autores_citados == []
    assert res[1].estado == "encontrado"
    assert res[1].livro is not None
    assert res[1].livro.book_id == 2


def test_desempata_titulo_homonimo_pelo_autor_e_retorna_ambiguo_sem_autor():
    cat = _catalogo_exemplo()
    obras = [
        {"tipo": "Livro", "titulo": "Obra Homonima"},
        {"tipo": "Livro", "titulo": "Obra Homonima", "autores": ["Autor Dois"]},
    ]

    res = enriquecer_livros_citados(cat, obras)

    assert len(res) == 2

    assert res[0].estado == "ambiguo"
    assert res[0].livro is None
    assert [lv.book_id for lv in res[0].candidatos] == [5, 6]

    assert res[1].estado == "encontrado"
    assert res[1].livro is not None
    assert res[1].livro.book_id == 6


def test_subtitulo_respeita_max_candidatos_subtitulo():
    cat = _catalogo_exemplo()
    obra = [{"tipo": "Livro", "titulo": "Fundamentos de Sistemas"}]

    res_limitado = enriquecer_livros_citados(cat, obra, max_candidatos_subtitulo=1)
    assert len(res_limitado) == 1
    assert res_limitado[0].estado == "nao_encontrado"
    assert res_limitado[0].livro is None
    assert res_limitado[0].candidatos == []

    res_permitido = enriquecer_livros_citados(cat, obra, max_candidatos_subtitulo=2)
    assert len(res_permitido) == 1
    assert res_permitido[0].estado == "ambiguo"
    assert res_permitido[0].livro is None
    assert [lv.book_id for lv in res_permitido[0].candidatos] == [3, 4]


def test_nao_encontrado_mantem_outros_livros_do_autor():
    cat = _catalogo_exemplo()
    obras = [
        {
            "tipo": "Livro",
            "titulo": "Livro Que Nao Existe No Calibre",
            "autores": ["Paul Halpern"],
        }
    ]

    res = enriquecer_livros_citados(cat, obras)

    assert len(res) == 1
    assert res[0].estado == "nao_encontrado"
    assert res[0].livro is None
    assert res[0].candidatos == []
    assert [lv.book_id for lv in res[0].outros_livros_autor] == [1, 2]