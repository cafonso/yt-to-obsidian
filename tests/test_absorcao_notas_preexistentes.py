"""Testes de absorção e preservação de notas pré-existentes (raiz do cofre ou Videos/)."""

from __future__ import annotations

from pathlib import Path

from models import AnaliseVideo
from vault_writer import ObsidianVaultWriter


def _analise_simples(titulo: str) -> AnaliseVideo:
    return AnaliseVideo(
        titulo_sugerido=titulo,
        resumo_executivo="Resumo estruturado novo.",
        takeaways_principais=["Takeaway 1", "Takeaway 2"],
        metricas_e_numeros=[],
        tensoes_e_riscos=[],
        agenda_e_previsoes=[],
        recursos_e_links=[],
        videos_citados=[],
        capitulos=[],
        temas=["Mechanistic Interpretability"],
        pessoas=[],
        obras=[],
        organizacoes=[],
        artefactos=[],
    )


def _dados_video(titulo: str, url: str) -> dict:
    return {
        "titulo": titulo,
        "canal": "Discover AI",
        "canal_url": "https://www.youtube.com/@code4AI",
        "data": "2026-07-03",
        "url": url,
    }


def test_absorve_nota_preexistente_da_raiz_sem_h2_e_remove_duplicada(tmp_path: Path):
    titulo = "The NEW Geometry Behind AI Reasoning (Princeton, Berkeley)"
    nota_antiga_raiz = tmp_path / f"{titulo}.md"
    nota_antiga_raiz.write_text(
        "### **The Economics and Complexity of AI Reasoning**\n\n"
        "* Ponto antigo importante.\n\n"
        "![[Pasted image 20260703145144.png]]\n",
        encoding="utf-8",
    )

    writer = ObsidianVaultWriter(str(tmp_path), validar_links=False)
    caminho_novo = writer.salvar_video(
        _dados_video(titulo, "https://www.youtube.com/watch?v=LU15Qc7A9Lw"),
        _analise_simples(titulo),
        data_leitura="2026-12-26",
    )

    assert caminho_novo == tmp_path / "Videos" / f"{titulo}.md"
    assert caminho_novo.exists()
    assert not nota_antiga_raiz.exists()

    texto = caminho_novo.read_text(encoding="utf-8")
    assert texto.startswith("---\ntipo: video\n")
    pos_resumo = texto.index("## 📝 Resumo Executivo")
    pos_preexist = texto.index("## 📝 Notas Pré-existentes")
    assert pos_resumo < pos_preexist
    assert "### **The Economics and Complexity of AI Reasoning**" in texto
    assert "![[Pasted image 20260703145144.png]]" in texto

    # Idempotência: reprocessar a nota não duplica nem aninha "## 📝 Notas Pré-existentes"
    writer.salvar_video(
        _dados_video(titulo, "https://www.youtube.com/watch?v=LU15Qc7A9Lw"),
        _analise_simples(titulo),
        data_leitura="2026-12-26",
    )
    texto_reproc = caminho_novo.read_text(encoding="utf-8")
    assert texto_reproc.count("## 📝 Notas Pré-existentes") == 1
    assert texto_reproc.count("![[Pasted image 20260703145144.png]]") == 1


def test_absorve_nota_solta_em_videos_para_subpasta_de_colecao(tmp_path: Path):
    titulo = "Introdução a Sistemas Operativos"
    pasta_videos = tmp_path / "Videos"
    pasta_videos.mkdir(parents=True)
    nota_antiga_videos = pasta_videos / f"{titulo}.md"
    nota_antiga_videos.write_text(
        "---\n"
        "tipo: video\n"
        'data_leitura: "2026-08-10"\n'
        'url: "https://www.youtube.com/watch?v=abc12345678"\n'
        "temas:\n"
        '  - "[[Kernel]]"\n'
        "---\n"
        "## 📝 Resumo Executivo\nResumo antigo.\n\n"
        "## ✍️ Apontamentos Pessoais\nNota manuscrita importante.\n",
        encoding="utf-8",
    )

    pasta_colecao = pasta_videos / "SO2026"
    pasta_colecao.mkdir(parents=True)

    writer = ObsidianVaultWriter(str(tmp_path), validar_links=False)
    caminho_subpasta = writer.salvar_video(
        _dados_video(titulo, "https://www.youtube.com/watch?v=abc12345678"),
        _analise_simples(titulo),
        data_leitura="2026-12-26",
        pasta_destino=pasta_colecao,
        prefixo_nota="Lição 01 - ",
        registar_diario=False,
    )

    assert caminho_subpasta == pasta_colecao / f"Lição 01 - {titulo}.md"
    assert caminho_subpasta.exists()
    assert not nota_antiga_videos.exists()

    texto = caminho_subpasta.read_text(encoding="utf-8")
    assert 'data_leitura: "2026-08-10"' in texto
    assert '"[[Kernel]]"' in texto
    assert "## ✍️ Apontamentos Pessoais" in texto
    assert "Nota manuscrita importante." in texto
    assert "Resumo antigo." not in texto


def test_nao_absorve_nota_na_raiz_de_outro_video_ou_entidade(tmp_path: Path):
    titulo = "Alan Turing"
    nota_pessoa = tmp_path / f"{titulo}.md"
    nota_pessoa.write_text(
        "---\ntipo: pessoa\n---\n# Alan Turing\nBiografia pessoal.\n",
        encoding="utf-8",
    )

    writer = ObsidianVaultWriter(str(tmp_path), validar_links=False)
    caminho_video = writer.salvar_video(
        _dados_video(titulo, "https://www.youtube.com/watch?v=vid11111111"),
        _analise_simples(titulo),
        data_leitura="2026-12-26",
    )

    assert nota_pessoa.exists()
    assert "Biografia pessoal." not in caminho_video.read_text(encoding="utf-8")

    # Outro vídeo com mesmo título mas URL diferente na raiz também não deve ser absorvido
    titulo2 = "Conferência IA"
    nota_outro_vid = tmp_path / f"{titulo2}.md"
    nota_outro_vid.write_text(
        '---\ntipo: video\nurl: "https://www.youtube.com/watch?v=OUTRO123456"\n---\nConteúdo de outro vídeo.\n',
        encoding="utf-8",
    )

    caminho_video2 = writer.salvar_video(
        _dados_video(titulo2, "https://www.youtube.com/watch?v=NOVO9876543"),
        _analise_simples(titulo2),
        data_leitura="2026-12-26",
    )

    assert nota_outro_vid.exists()
    assert "Conteúdo de outro vídeo." not in caminho_video2.read_text(encoding="utf-8")


def test_fusao_yaml_nao_mistura_listas_de_chaves_seguintes(tmp_path: Path):
    """Regressão: (?ms) fazia `obras:` engolir `artefactos:` e `organizacoes:` no frontmatter."""
    from vault.entidades import _extrair_itens_lista_yaml, _fundir_lista_yaml_no_frontmatter

    conteudo = (
        "---\n"
        "tipo: video\n"
        "temas:\n"
        '  - "[[Tema A]]"\n'
        "pessoas:\n"
        '  - "[[Stuart Russell]]"\n'
        "obras:\n"
        '  - "[[DiscoLoop Paper]]"\n'
        "videos_citados: []\n"
        "artefactos:\n"
        '  - "[[Claude Sonnet 5]]"\n'
        "organizacoes:\n"
        '  - "[[Anthropic]]"\n'
        "---\n"
        "# Título\n"
    )

    fm = conteudo.split("---\n", 2)[1]
    assert _extrair_itens_lista_yaml(fm, "temas") == ["[[Tema A]]"]
    assert _extrair_itens_lista_yaml(fm, "pessoas") == ["[[Stuart Russell]]"]
    assert _extrair_itens_lista_yaml(fm, "obras") == ["[[DiscoLoop Paper]]"]
    assert _extrair_itens_lista_yaml(fm, "videos_citados") == []
    assert _extrair_itens_lista_yaml(fm, "artefactos") == ["[[Claude Sonnet 5]]"]
    assert _extrair_itens_lista_yaml(fm, "organizacoes") == ["[[Anthropic]]"]

    fundido = _fundir_lista_yaml_no_frontmatter(conteudo, "obras", ["[[Outro Paper]]"])
    fm_fundido = fundido.split("---\n", 2)[1]
    assert _extrair_itens_lista_yaml(fm_fundido, "obras") == [
        "[[DiscoLoop Paper]]",
        "[[Outro Paper]]",
    ]
    assert _extrair_itens_lista_yaml(fm_fundido, "artefactos") == ["[[Claude Sonnet 5]]"]
    assert _extrair_itens_lista_yaml(fm_fundido, "organizacoes") == ["[[Anthropic]]"]

