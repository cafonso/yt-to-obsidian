from pathlib import Path

from models import AnaliseVideo
from vault.core import ObsidianVaultWriter, limpar_nome_ficheiro


def _analise_minima(titulo_sugerido: str) -> AnaliseVideo:
    return AnaliseVideo(
        titulo_sugerido=titulo_sugerido,
        resumo_executivo="Resumo de teste.",
        takeaways_principais=["Ponto 1"],
        pessoas=[],
        obras=[],
        temas=["Arquitetura de Dados"],
        organizacoes=[],
        artefactos=[],
        recursos_e_links=[],
        capitulos=[],
    )


def test_preserva_capitulo_quando_excede_120_caracteres():
    titulo_longo = (
        "Designing Data Intensive Applications Chapter Summary Playlist - "
        "Distributed Data Systems Deep Dive Discussion - Chapter 3: Storage and Retrieval"
    )
    assert len(titulo_longo) > 120

    nome = limpar_nome_ficheiro(titulo_longo)
    assert len(nome) <= 120
    assert "#" not in nome
    assert "Cap. 3" in nome


def test_preserva_parte_e_episodio_sem_hash():
    parte_longa = (
        "Série Completa de Engenharia de Software e Sistemas Distribuídos em Produção - "
        "Análise Prática e Casos Reais - Parte 4"
    )
    ep_longo = (
        "Conversas Longas Sobre Compiladores, Linguagens e Máquinas Virtuais com Convidados - "
        "Discussão Técnica Detalhada - Episode 12"
    )

    nome_parte = limpar_nome_ficheiro(parte_longa)
    nome_ep = limpar_nome_ficheiro(ep_longo)

    assert len(nome_parte) <= 120
    assert "#" not in nome_parte
    assert "Parte 4" in nome_parte

    assert len(nome_ep) <= 120
    assert "#" not in nome_ep
    assert "Ep. 12" in nome_ep


def test_dois_capitulos_longos_nao_se_sobrepoem_no_cofre(tmp_path: Path):
    writer = ObsidianVaultWriter(vault_path=str(tmp_path), validar_links=False)

    prefixo = (
        "Designing Data Intensive Applications Chapter Summary Playlist - "
        "Estudo Guiado de Sistemas de Dados Intensivos "
    )
    dados_cap1 = {
        "titulo": f"{prefixo} - Chapter 1: Reliable, Scalable, and Maintainable Applications",
        "canal": "Canal Teste",
        "canal_url": "https://www.youtube.com/@teste",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=vidCap001",
        "descricao": "Capítulo 1",
    }
    dados_cap2 = {
        "titulo": f"{prefixo} - Chapter 2: Data Models and Query Languages",
        "canal": "Canal Teste",
        "canal_url": "https://www.youtube.com/@teste",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=vidCap002",
        "descricao": "Capítulo 2",
    }

    caminho1 = writer.salvar_video(
        dados_cap1,
        _analise_minima(dados_cap1["titulo"]),
        data_leitura="2026-12-06",
    )
    caminho2 = writer.salvar_video(
        dados_cap2,
        _analise_minima(dados_cap2["titulo"]),
        data_leitura="2026-12-06",
    )

    assert caminho1.exists()
    assert caminho2.exists()
    assert caminho1 != caminho2
    assert "Cap. 1" in caminho1.stem
    assert "Cap. 2" in caminho2.stem

    diario = (tmp_path / "2026-12-06.md").read_text(encoding="utf-8")
    assert f"[[{caminho1.stem}]]" in diario
    assert f"[[{caminho2.stem}]]" in diario


def test_colisao_de_url_diferente_desambigua_sem_apagar_nota_anterior(tmp_path: Path):
    writer = ObsidianVaultWriter(vault_path=str(tmp_path), validar_links=False)

    titulo_comum = "Resumo Semanal de Tecnologia e Engenharia"
    v1 = {
        "titulo": titulo_comum,
        "canal": "Canal A",
        "canal_url": "https://www.youtube.com/@canala",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=abc111XYZ",
        "descricao": "Primeiro vídeo",
    }
    v2 = {
        "titulo": titulo_comum,
        "canal": "Canal B",
        "canal_url": "https://www.youtube.com/@canalb",
        "data": "2026-12-06",
        "url": "https://www.youtube.com/watch?v=def222UVW",
        "descricao": "Segundo vídeo",
    }

    p1 = writer.salvar_video(v1, _analise_minima(titulo_comum), data_leitura="2026-12-06")
    p2 = writer.salvar_video(v2, _analise_minima(titulo_comum), data_leitura="2026-12-06")

    assert p1.exists()
    assert p2.exists()
    assert p1 != p2
    assert "#" not in p2.stem
    assert "abc111XYZ" in p1.read_text(encoding="utf-8")
    assert "def222UVW" in p2.read_text(encoding="utf-8")