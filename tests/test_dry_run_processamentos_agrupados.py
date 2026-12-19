from dataclasses import dataclass
from pathlib import Path



from pkm_grouping_threads import (
    FIO_MARCADOR_FIM,
    FIO_MARCADOR_INICIO,
    JsonThreadStateStore,
    LessonEntry,
    MOC_MARCADOR_FIM,
    MOC_MARCADOR_INICIO,
    MocData,
    ThreadState,
    build_moc_data,
    renderizar_bloco_fio_markdown,
    renderizar_moc_markdown,
    run_resumable_thread,
    substituir_bloco_marcado,
)

@dataclass
class ResultadoDryRun:
    pasta_destino: Path
    moc_gerado: Path
    notas_atualizadas: list[Path]
    total_arestas_aceites: int
    total_arestas_rejeitadas: int


def executar_dry_run_cofre(
    *,
    pasta_destino: Path,
    moc_data: MocData,
    estado_fio: ThreadState,
    titulos_videos: dict[str, str],
) -> ResultadoDryRun:
    pasta_destino.mkdir(parents=True, exist_ok=True)
    pasta_disciplinas = pasta_destino / "disciplinas"
    pasta_videos = pasta_destino / "videos"
    pasta_disciplinas.mkdir(parents=True, exist_ok=True)
    pasta_videos.mkdir(parents=True, exist_ok=True)

    # 1. MOC da disciplina (idempotente)
    caminho_moc = pasta_disciplinas / f"MOC - {moc_data.course_slug}.md"
    moc_existente = caminho_moc.read_text(encoding="utf-8") if caminho_moc.exists() else ""
    moc_atualizado = substituir_bloco_marcado(
        moc_existente,
        MOC_MARCADOR_INICIO,
        MOC_MARCADOR_FIM,
        renderizar_moc_markdown(moc_data),
    )
    caminho_moc.write_text(moc_atualizado, encoding="utf-8")

    # 2. Notas de vídeo com bloco do fio de meada (idempotente)
    notas_tocadas: list[Path] = []
    for tarefa in estado_fio.processed_tasks:
        titulo = titulos_videos.get(tarefa.video_id, tarefa.video_id)
        caminho_nota = pasta_videos / f"{tarefa.video_id}.md"

        if caminho_nota.exists():
            conteudo_base = caminho_nota.read_text(encoding="utf-8")
        else:
            conteudo_base = f"# {titulo}\n\nNotas manuais do utilizador.\n"

        bloco_fio = renderizar_bloco_fio_markdown(
            tarefa=tarefa,
            arestas=estado_fio.edges,
            max_depth=estado_fio.max_depth,
        )
        conteudo_final = substituir_bloco_marcado(
            conteudo_base,
            FIO_MARCADOR_INICIO,
            FIO_MARCADOR_FIM,
            bloco_fio,
        )
        caminho_nota.write_text(conteudo_final, encoding="utf-8")
        notas_tocadas.append(caminho_nota)

    aceites = sum(1 for e in estado_fio.edges if e.accepted)
    rejeitadas = sum(1 for e in estado_fio.edges if not e.accepted)

    return ResultadoDryRun(
        pasta_destino=pasta_destino,
        moc_gerado=caminho_moc,
        notas_atualizadas=notas_tocadas,
        total_arestas_aceites=aceites,
        total_arestas_rejeitadas=rejeitadas,
    )

def test_dry_run_em_pasta_descartavel_e_idempotente(tmp_path):
    pasta_estado = tmp_path / "estado"
    pasta_cofre_teste = tmp_path / "cofre_dry_run"

    store = JsonThreadStateStore(pasta_estado)
    canais = {
        "v1": "ch_aula",
        "v2": "ch_aula",
        "v3": "ch_aula",
        "v4": "ch_aula",
        "ext": "ch_outro",
    }
    citacoes = {
        "v1": ["v2", "ext", "v1"],
        "v2": ["v3"],
        "v3": ["v4"],
        "v4": [],
    }
    titulos = {
        "v1": "Aula 01 — Fundamentos",
        "v2": "Aula 02 — Aprofundamento",
        "v3": "Aula 03 — Casos Limite",
        "b1": "Sessão Bónus — Perguntas e Respostas",
    }

    estado = run_resumable_thread(
        store=store,
        thread_id="fio_dry_1",
        root_video_id="v1",
        root_channel_id="ch_aula",
        max_depth=2,
        get_channel_id=lambda vid: canais.get(vid),
        extract_cited_ids=lambda vid: citacoes.get(vid, []),
    )

    moc = build_moc_data(
        course_slug="disciplina-exemplo",
        course_title="Disciplina Exemplo",
        entries=[
            LessonEntry(video_id="b1", title=titulos["b1"], lesson_order=1, is_bonus=True),
            LessonEntry(video_id="v2", title=titulos["v2"], lesson_order=2),
            LessonEntry(video_id="v1", title=titulos["v1"], lesson_order=1),
        ],
    )

    res1 = executar_dry_run_cofre(
        pasta_destino=pasta_cofre_teste,
        moc_data=moc,
        estado_fio=estado,
        titulos_videos=titulos,
    )
    res2 = executar_dry_run_cofre(
        pasta_destino=pasta_cofre_teste,
        moc_data=moc,
        estado_fio=estado,
        titulos_videos=titulos,
    )

    texto_moc = res1.moc_gerado.read_text(encoding="utf-8")
    assert texto_moc.count(MOC_MARCADOR_INICIO) == 1
    assert texto_moc.count(MOC_MARCADOR_FIM) == 1
    assert texto_moc.index("[[v1|Aula 01 — Fundamentos]]") < texto_moc.index(
        "[[b1|Sessão Bónus — Perguntas e Respostas]]"
    )

    nota_v2 = (pasta_cofre_teste / "videos" / "v2.md").read_text(encoding="utf-8")
    assert "Notas manuais do utilizador." in nota_v2
    assert nota_v2.count(FIO_MARCADOR_INICIO) == 1
    assert nota_v2.count(FIO_MARCADOR_FIM) == 1
    assert res1.total_arestas_aceites == 2
    assert res1.total_arestas_rejeitadas == 3
    assert len(res2.notas_atualizadas) == 3


