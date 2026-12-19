from dataclasses import dataclass
from pathlib import Path

from pkm_grouping_threads import (
    FIO_MARCADOR_FIM,
    FIO_MARCADOR_INICIO,
    MOC_MARCADOR_FIM,
    MOC_MARCADOR_INICIO,
    MocData,
    ThreadState,
    renderizar_bloco_fio_markdown,
    renderizar_moc_markdown,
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