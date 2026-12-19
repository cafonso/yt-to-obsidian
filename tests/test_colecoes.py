from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from models import ColecaoMOC, ItemColecao
from vault.colecoes import ColecoesWriter


from vault.colecoes import construir_colecao_moc


def _dados_playlist_ficticios(total: int = 5) -> dict:
    return {
        "colecao_id": "PL123456",
        "titulo": "Curso Teste Python",
        "canal": "Canal Exemplo",
        "canal_url": "https://www.youtube.com/@exemplo",
        "url_colecao": "https://www.youtube.com/playlist?list=PL123456",
        "descricao": "Playlist fictícia para testes.",
        "itens": [
            {
                "ordem": i,
                "video_id": f"vid_{i:02d}",
                "titulo": f"Aula {i}",
                "url": f"https://www.youtube.com/watch?v=vid_{i:02d}",
                "duracao_segundos": 600 * i,
                "data_publicacao": "2026-12-01",
            }
            for i in range(1, total + 1)
        ],
    }


def test_construir_colecao_moc_numeracao_e_bonus_no_fim():
    dados = _dados_playlist_ficticios(total=5)

    colecao = construir_colecao_moc(
        dados,
        tipo_colecao="disciplina",
        nome=" Curso Override ",
        codigo_pasta="04-cursos",
        prefixo_item="AULA",
        bonus_ultimos=2,
        rotulo_bonus="Extra",
        tags_extra=["#python", " pkm "],
    )

    assert colecao.nome == "Curso Override"
    assert colecao.tipo_colecao == "disciplina"
    assert colecao.codigo_pasta == "04-cursos"
    assert colecao.prefixo_item == "AULA"
    assert len(colecao.itens) == 5

    # Numeração sequencial 1..5
    assert [item.ordem for item in colecao.itens] == [1, 2, 3, 4, 5]

    # Primeiros 3 itens não são bónus
    for item in colecao.itens[:3]:
        assert item.e_bonus is False
        assert item.rotulo_bonus is None
        assert item.estado == "pendente"

    # Últimos 2 itens ficam marcados como bónus
    for item in colecao.itens[3:]:
        assert item.e_bonus is True
        assert item.rotulo_bonus == "Extra"
        assert item.estado == "pendente"


def test_construir_colecao_moc_bonus_zero_e_maior_que_total():
    dados = _dados_playlist_ficticios(total=3)

    sem_bonus = construir_colecao_moc(dados, bonus_ultimos=0)
    assert all(not item.e_bonus and item.rotulo_bonus is None for item in sem_bonus.itens)

    todos_bonus = construir_colecao_moc(dados, bonus_ultimos=10)
    assert all(item.e_bonus and item.rotulo_bonus == "Bónus" for item in todos_bonus.itens)


def test_construir_colecao_moc_lista_vazia_e_campos_nulos():
    dados = {
        "titulo": None,
        "itens": [],
    }

    colecao = construir_colecao_moc(dados, bonus_ultimos=2)
    assert colecao.nome == "Coleção"
    assert colecao.itens == []

class FakeCore:
    """Substituto mínimo de ObsidianVaultWriter para testes isolados em tmp_path."""

    def __init__(self, vault_path: Path):
        self.vault_path = vault_path
        self.pasta_videos = vault_path / "Videos"
        self.pasta_videos.mkdir(parents=True, exist_ok=True)

    def _escrever_atomico(self, caminho: Path, conteudo: str) -> None:
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(conteudo, encoding="utf-8")

    def _inserir_antes_resenha(self, conteudo: str, bloco_novo: str) -> str | None:
        marcador = "## Resenha"
        if marcador not in conteudo:
            return None
        antes, depois = conteudo.split(marcador, 1)
        return antes.rstrip() + "\n\n" + bloco_novo + "\n\n" + marcador + depois


@pytest.fixture
def writer(tmp_path: Path) -> ColecoesWriter:
    core = FakeCore(tmp_path)
    return ColecoesWriter(core)  # type: ignore[arg-type]


@pytest.fixture
def colecao_parcial() -> ColecaoMOC:
    return ColecaoMOC(
        colecao_id="PL12345",
        tipo_colecao="disciplina",
        nome="Sistemas Operativos Avançados",
        codigo_pasta="SO2026",
        prefixo_item="Lição",
        canal_ou_origem="Prof. Exemplo",
        url_colecao="https://www.youtube.com/playlist?list=PL12345",
        descricao="Curso introdutório e avançado.",
        itens=[
            ItemColecao(
                ordem=1,
                video_id="v1",
                titulo="Memória Virtual",
                url="https://youtu.be/v1",
                duracao_segundos=1500,
                estado="processado",
            ),
            ItemColecao(
                ordem=2,
                video_id="v2",
                titulo="Escalonamento de Processos",
                url="https://youtu.be/v2",
                duracao_segundos=3720,
                estado="pendente",
            ),
            ItemColecao(
                ordem=3,
                video_id="v3",
                titulo="Sessão Extra Q&A",
                url="https://youtu.be/v3",
                e_bonus=True,
                rotulo_bonus="Extra",
                estado="processado",
            ),
        ],
    )


def test_pasta_e_nomenclatura_com_codigo_e_prefixo(writer: ColecoesWriter, colecao_parcial: ColecaoMOC):
    pasta = writer.obter_pasta_colecao(colecao_parcial)
    assert pasta.name == "SO2026"
    assert writer.nome_base_moc(colecao_parcial) == "SO2026"

    stem = writer.formatar_stem_item(colecao_parcial, colecao_parcial.itens[0])
    assert stem == "Lição 01 - Memória Virtual"


def test_criar_moc_parcial_com_bonus(writer: ColecoesWriter, colecao_parcial: ColecaoMOC):
    caminho_moc = writer.salvar_ou_atualizar_moc(
        colecao_parcial,
        data_leitura="2026-12-17",
    )

    assert caminho_moc.exists()
    texto = caminho_moc.read_text(encoding="utf-8")

    assert 'data_primeira_leitura: "2026-12-17"' in texto
    assert 'data_atualizacao: "2026-12-17"' in texto
    assert "itens_processados: 2" in texto
    assert "itens_bonus: 1" in texto
    assert "[[Lição 01 - Memória Virtual]]" in texto
    assert "*Escalonamento de Processos (pendente)*" in texto
    assert "## 🎁 Bónus e Complementares" in texto
    assert "[[Lição 03 - Sessão Extra Q&A]] — *Extra*" in texto


def test_preserva_data_primeira_leitura_e_atualiza_diario_outro_dia(
    writer: ColecoesWriter,
    colecao_parcial: ColecaoMOC,
):
    # Dia 1: criação parcial
    caminho_moc = writer.salvar_ou_atualizar_moc(
        colecao_parcial,
        data_leitura="2026-12-17",
    )

    # Dia 2: item 2 concluído -> continuação
    colecao_parcial.itens[1].estado = "processado"
    writer.salvar_ou_atualizar_moc(
        colecao_parcial,
        data_leitura="2026-12-18",
    )

    texto_moc = caminho_moc.read_text(encoding="utf-8")
    assert 'data_primeira_leitura: "2026-12-17"' in texto_moc
    assert 'data_atualizacao: "2026-12-18"' in texto_moc
    assert "itens_processados: 3" in texto_moc

    diario_d1 = (writer.core.vault_path / "2026-12-17.md").read_text(encoding="utf-8")
    diario_d2 = (writer.core.vault_path / "2026-12-18.md").read_text(encoding="utf-8")
    assert "# [[SO2026]] — Início" in diario_d1
    assert "# [[SO2026]] — Continuação" in diario_d2


def test_nao_duplica_bloco_no_diario_no_mesmo_dia(
    writer: ColecoesWriter,
    colecao_parcial: ColecaoMOC,
):
    writer.salvar_ou_atualizar_moc(colecao_parcial, data_leitura="2026-12-17")

    colecao_parcial.itens[1].estado = "processado"
    writer.salvar_ou_atualizar_moc(
        colecao_parcial,
        data_leitura="2026-12-17",
        modo_diario="reprocessamento",
    )

    diario = (writer.core.vault_path / "2026-12-17.md").read_text(encoding="utf-8")
    assert diario.count("# [[SO2026]] —") == 1
    assert "- [Reprocessamento 2026-12-17] Progresso: `3/3` em [[SO2026]]" in diario


def test_vincular_nota_individual_idempotente(
    writer: ColecoesWriter,
    colecao_parcial: ColecaoMOC,
):
    pasta = writer.obter_pasta_colecao(colecao_parcial)
    caminho_nota = pasta / "Lição 01 - Memória Virtual.md"
    caminho_nota.write_text(
        "---\n"
        "tipo: video\n"
        'titulo: "Memória Virtual"\n'
        "---\n\n"
        "Corpo da nota intacto.\n",
        encoding="utf-8",
    )

    item = colecao_parcial.itens[0]
    writer.vincular_nota_individual(caminho_nota, colecao_parcial, item)
    writer.vincular_nota_individual(caminho_nota, colecao_parcial, item)  # idempotente

    texto = caminho_nota.read_text(encoding="utf-8")
    chaves_colecao = [ln for ln in texto.splitlines() if ln.startswith("colecao:")]
    assert len(chaves_colecao) == 1
    assert 'colecao: "[[SO2026]]"' in texto
    assert 'tipo_colecao: "disciplina"' in texto
    assert "ordem_colecao: 1" in texto
    assert "bonus_colecao: false" in texto
    assert "Corpo da nota intacto." in texto
    
def test_preserva_anotacoes_manuais_ao_atualizar_moc(
    writer: ColecoesWriter,
    colecao_parcial: ColecaoMOC,
):
    caminho_moc = writer.salvar_ou_atualizar_moc(
        colecao_parcial,
        data_leitura="2026-12-17",
    )

    anotacao_manual = "## 📌 Minhas Notas de Estudo\n\n- Rever paginação em dois níveis antes do exame."
    conteudo_com_nota = (
        caminho_moc.read_text(encoding="utf-8").rstrip()
        + "\n\n---\n\n"
        + anotacao_manual
        + "\n"
    )
    caminho_moc.write_text(conteudo_com_nota, encoding="utf-8")

    colecao_parcial.itens[1].estado = "processado"
    writer.salvar_ou_atualizar_moc(
        colecao_parcial,
        data_leitura="2026-12-18",
    )

    texto_final = caminho_moc.read_text(encoding="utf-8")
    assert "## 📌 Minhas Notas de Estudo" in texto_final
    assert "Rever paginação em dois níveis antes do exame." in texto_final
    assert "itens_processados: 3" in texto_final
    
def test_insere_no_diario_antes_da_resenha(
    writer: ColecoesWriter,
    colecao_parcial: ColecaoMOC,
):
    from vault.core import ObsidianVaultWriter

    # Usa o método real de inserção antes da resenha para testar o encaixe
    writer.core._inserir_antes_resenha = (  # type: ignore[method-assign]
        lambda conteudo, bloco_novo: ObsidianVaultWriter._inserir_antes_resenha(
            writer.core, conteudo, bloco_novo
        )
    )

    caminho_diario = writer.core.vault_path / "2026-12-17.md"
    caminho_diario.write_text(
        "Notas iniciais da manhã.\n\n# Resenha do dia\n\nDia calmo de código.\n",
        encoding="utf-8",
    )

    writer.salvar_ou_atualizar_moc(colecao_parcial, data_leitura="2026-12-17")

    texto = caminho_diario.read_text(encoding="utf-8")
    pos_colecao = texto.index("# [[SO2026]] — Início")
    pos_resenha = texto.index("# Resenha do dia")

    assert pos_colecao < pos_resenha
    assert "Dia calmo de código." in texto


def test_anexa_no_diario_quando_nao_ha_resenha(
    writer: ColecoesWriter,
    colecao_parcial: ColecaoMOC,
):
    from vault.core import ObsidianVaultWriter

    writer.core._inserir_antes_resenha = (  # type: ignore[method-assign]
        lambda conteudo, bloco_novo: ObsidianVaultWriter._inserir_antes_resenha(
            writer.core, conteudo, bloco_novo
        )
    )

    caminho_diario = writer.core.vault_path / "2026-12-17.md"
    caminho_diario.write_text("Apenas um apontamento solto.\n", encoding="utf-8")

    writer.salvar_ou_atualizar_moc(colecao_parcial, data_leitura="2026-12-17")

    texto = caminho_diario.read_text(encoding="utf-8")
    assert texto.startswith("Apenas um apontamento solto.")
    assert texto.index("Apenas um apontamento solto.") < texto.index("# [[SO2026]] — Início")


def test_processar_colecao_cria_notas_na_subpasta_e_atualiza_moc(tmp_path: Path, monkeypatch):
    import main as main_mod
    from models import AnaliseVideo
    from vault.core import ObsidianVaultWriter

    vault = tmp_path / "Vault"
    (vault / "Videos").mkdir(parents=True)
    (vault / "Pessoas").mkdir(parents=True)
    (vault / "Obras").mkdir(parents=True)
    (vault / "Temas").mkdir(parents=True)

    writer = ObsidianVaultWriter(str(vault), validar_links=False)

    dados_playlist = {
        "colecao_id": "PL999",
        "titulo": "Curso de Sistemas",
        "canal": "Prof. Teste",
        "canal_url": "https://www.youtube.com/@profteste",
        "url_colecao": "https://www.youtube.com/playlist?list=PL999",
        "descricao": "Descrição do curso.",
        "itens": [
            {
                "ordem": 1,
                "video_id": "vid_a",
                "titulo": "Introdução",
                "url": "https://www.youtube.com/watch?v=vid_a",
                "duracao_segundos": 300,
                "data_publicacao": "2026-12-01",
            },
            {
                "ordem": 2,
                "video_id": "vid_b",
                "titulo": "Processos",
                "url": "https://www.youtube.com/watch?v=vid_b",
                "duracao_segundos": 420,
                "data_publicacao": "2026-12-02",
            },
        ],
    }

    class FakeExtractor:
        def extrair_playlist(self, _url):
            return dados_playlist

        def extrair_tudo(self, url):
            vid = url.split("v=")[-1]
            return {
                "id": vid,
                "titulo": f"Titulo {vid}",
                "canal": "Prof. Teste",
                "canal_url": "https://www.youtube.com/@profteste",
                "data": "2026-12-01",
                "url": url,
                "duracao_segundos": 300,
                "transcricao": "linha 1\nlinha 2",
                "caminho_audio": None,
            }

    class FakeEstado:
        def carregar(self, _d, forcar=False):
            return SimpleNamespace()

        def guardar(self, *args, **kwargs):
            pass

    class FakeAnalyzer:
        estado_pipeline = FakeEstado()

        def analisar(self, dados_video, forcar=False):
            return AnaliseVideo(
                titulo_sugerido=f"Resumo {dados_video['id']}",
                resumo_executivo="Resumo curto.",
                takeaways_principais=["Ponto 1"],
                temas=["Sistemas"],
            )

    import servicos as servicos_mod

    monkeypatch.setattr(servicos_mod, "extrair_id_youtube", lambda u: u.split("v=")[-1] if "v=" in u else None)

    # 1.ª execução: apenas 1 vídeo (max_videos=1)
    caminho_moc = main_mod.processar_colecao(
        "https://www.youtube.com/playlist?list=PL999",
        FakeExtractor(),  # type: ignore[arg-type]
        FakeAnalyzer(),  # type: ignore[arg-type]
        writer,
        tipo_colecao="disciplina",
        codigo_pasta="SO2026",
        prefixo_item="Lição",
        processar_videos=True,
        max_videos=1,
        vault_path=vault,
        data_leitura="2026-12-18",
    )

    pasta_colecao = vault / "Videos" / "SO2026"
    nota_1 = pasta_colecao / "Lição 01 - Resumo vid_a.md"
    nota_2 = pasta_colecao / "Lição 02 - Resumo vid_b.md"

    assert caminho_moc == pasta_colecao / "SO2026.md"
    assert nota_1.exists()
    assert not nota_2.exists()
    # Não deve ter criado notas soltas na raiz de Videos/
    assert not (vault / "Videos" / "Resumo vid_a.md").exists()
    assert not (vault / "Videos" / "Lição 01 - Introdução.md").exists()

    texto_n1 = nota_1.read_text(encoding="utf-8")
    assert 'colecao: "[[SO2026]]"' in texto_n1
    assert 'tipo_colecao: "disciplina"' in texto_n1
    assert "ordem_colecao: 1" in texto_n1

    texto_moc_1 = caminho_moc.read_text(encoding="utf-8")
    assert "itens_processados: 1" in texto_moc_1
    assert "| 01 | `5m` | ✅ | [[Lição 01 - Resumo vid_a]] |" in texto_moc_1
    assert "| 02 | `7m` | ⏳ | *Processos (pendente)*" in texto_moc_1

    # 2.ª execução: retoma e processa o 2.º vídeo mantendo o 1.º como processado
    main_mod.processar_colecao(
        "https://www.youtube.com/playlist?list=PL999",
        FakeExtractor(),  # type: ignore[arg-type]
        FakeAnalyzer(),  # type: ignore[arg-type]
        writer,
        tipo_colecao="disciplina",
        codigo_pasta="SO2026",
        prefixo_item="Lição",
        processar_videos=True,
        vault_path=vault,
        data_leitura="2026-12-18",
    )

    assert nota_2.exists()
    texto_moc_2 = caminho_moc.read_text(encoding="utf-8")
    assert "itens_processados: 2" in texto_moc_2
    assert "| 01 | `5m` | ✅ | [[Lição 01 - Resumo vid_a]] |" in texto_moc_2
    assert "| 02 | `7m` | ✅ | [[Lição 02 - Resumo vid_b]] |" in texto_moc_2
    assert texto_moc_2.count("## 🗂️ Resumos dos Vídeos") == 1
    assert "yt-colecao-resumo:" not in texto_moc_2
    assert "===========================" in texto_moc_2
    assert "=== METADADOS DO VÍDEO ===" in texto_moc_2
    assert "# [[Lição 01 - Resumo vid_a]]" in texto_moc_2
    assert "# [[Lição 02 - Resumo vid_b]]" in texto_moc_2


def test_moc_preserva_texto_manual_e_limpa_duplicados_ou_marcadores(tmp_path: Path):
    from vault.core import ObsidianVaultWriter

    vault = tmp_path / "Vault"
    (vault / "Videos").mkdir(parents=True)
    writer = ObsidianVaultWriter(str(vault), validar_links=False)
    colecoes_writer = ColecoesWriter(writer)

    colecao = construir_colecao_moc(
        _dados_playlist_ficticios(total=2),
        tipo_colecao="disciplina",
        codigo_pasta="SO2026",
        prefixo_item="Lição",
    )
    colecao.itens[0].estado = "processado"
    colecao.itens[0].stem_nota = "Lição 01 - Aula 1"

    pasta = colecoes_writer.obter_pasta_colecao(colecao)
    caminho_moc = pasta / "SO2026.md"
    caminho_moc.write_text(
        "---\n"
        "tipo: colecao_moc\n"
        'data_primeira_leitura: "2026-12-01"\n'
        "---\n"
        "# 📚 Curso Teste Python\n\n"
        "## 🎯 Sequência Principal\n\n"
        "| 01 | `10m` | ✅ | [[Lição 01 - Aula 1]] |\n\n"
        "---\n\n"
        "## Notas Pessoais\n\n"
        "Texto introduzido manualmente pelo utilizador.\n\n"
        "---\n\n"
        "## 🗂️ Resumos dos Vídeos\n\n"
        "---\n\n"
        "## 🗂️ Resumos dos Vídeos\n\n"
        "<!-- yt-colecao-resumo:inicio id=vid_01 -->\n"
        "===========================\n"
        "# [[Lição 01 - Aula 1]]\n"
        "=== METADADOS DO VÍDEO ===\n"
        "Título: Aula 1\n"
        "Link: https://www.youtube.com/watch?v=vid_01\n\n"
        "--- Descrição ---\n"
        "Desc 1\n"
        "<!-- yt-colecao-resumo:fim id=vid_01 -->\n",
        encoding="utf-8",
    )

    colecoes_writer.salvar_ou_atualizar_moc(colecao, data_leitura="2026-12-19", registar_diario=False)
    resultado = caminho_moc.read_text(encoding="utf-8")

    assert resultado.count("## 🗂️ Resumos dos Vídeos") == 1
    assert "yt-colecao-resumo:" not in resultado
    assert "## Notas Pessoais" in resultado
    assert "Texto introduzido manualmente pelo utilizador." in resultado
    assert "===========================\n# [[Lição 01 - Aula 1]]" in resultado
    assert "Link: https://www.youtube.com/watch?v=vid_01" in resultado


def test_moc_nao_confunde_cabecalhos_na_descricao_com_seccoes_manuais(tmp_path: Path):
    from vault.core import ObsidianVaultWriter

    vault = tmp_path / "Vault"
    (vault / "Videos").mkdir(parents=True)
    writer = ObsidianVaultWriter(str(vault), validar_links=False)
    colecoes_writer = ColecoesWriter(writer)

    colecao = construir_colecao_moc(
        _dados_playlist_ficticios(total=1),
        tipo_colecao="playlist",
        codigo_pasta="EdgeCase",
    )
    colecao.itens[0].estado = "processado"
    colecao.itens[0].stem_nota = "01 - Aula 1"

    pasta = colecoes_writer.obter_pasta_colecao(colecao)
    caminho_moc = pasta / "EdgeCase.md"
    caminho_moc.write_text(
        "---\n"
        "tipo: colecao_moc\n"
        'data_primeira_leitura: "2026-12-01"\n'
        "---\n"
        "# 📚 Curso Teste Python\n\n"
        "## 🎯 Sequência Principal\n\n"
        "| 01 | `10m` | ✅ | [[01 - Aula 1]] |\n\n"
        "---\n\n"
        "## Notas Reais\n\n"
        "Texto meu.\n\n"
        "---\n\n"
        "## 🗂️ Resumos dos Vídeos\n\n"
        "===========================\n"
        "# [[01 - Aula 1]]\n"
        "=== METADADOS DO VÍDEO ===\n"
        "Título: Aula 1\n"
        "Link: https://www.youtube.com/watch?v=vid_01\n\n"
        "--- Descrição ---\n"
        "## Links citados na descrição\n"
        "https://exemplo.com\n"
        "===========================\n"
        "Outro texto da mesma descrição.\n",
        encoding="utf-8",
    )

    colecoes_writer.salvar_ou_atualizar_moc(colecao, data_leitura="2026-12-19", registar_diario=False)
    resultado = caminho_moc.read_text(encoding="utf-8")

    # A secção manual legítima é preservada uma única vez
    assert resultado.count("## Notas Reais") == 1
    assert "Texto meu." in resultado
    # O `## Links citados na descrição` NÃO deve aparecer duplicado como secção manual
    assert resultado.count("## Links citados na descrição") == 1
    assert resultado.count("## 🗂️ Resumos dos Vídeos") == 1


def test_escrever_atomico_faz_retry_e_fallback_em_permission_error(tmp_path: Path, monkeypatch):
    from vault.core import ObsidianVaultWriter

    vault = tmp_path / "Vault"
    vault.mkdir()
    writer = ObsidianVaultWriter(str(vault), validar_links=False)
    alvo = vault / "Videos" / "Megaprojetos" / "Megaprojetos.md"

    tentativas = {"n": 0}

    def fake_replace(src, dst):
        tentativas["n"] += 1
        raise PermissionError(5, "Acesso negado", str(dst))

    monkeypatch.setattr("vault.core.os.replace", fake_replace)
    monkeypatch.setattr("vault.core.time.sleep", lambda _s: None)

    writer._escrever_atomico(alvo, "# Conteúdo atualizado\n")

    assert tentativas["n"] == 5
    assert alvo.read_text(encoding="utf-8") == "# Conteúdo atualizado\n"