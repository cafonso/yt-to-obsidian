from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol


class ThreadEdgeReason(StrEnum):
    EM_FILA = "em_fila"
    ALCANCADA_PROF_MAX = "alcancada_prof_max"
    JA_VISITADO = "ja_visitado"
    CANAL_DIFERENTE = "canal_diferente"
    REF_CIRCULAR = "ref_circular"


@dataclass(frozen=True)
class PlaylistRef:
    playlist_id: str
    playlist_title: str = ""
    index: int | None = None


@dataclass(frozen=True)
class CourseRef:
    course_slug: str
    course_title: str = ""
    module: str | None = None
    lesson_order: int | None = None
    is_bonus: bool = False


@dataclass(frozen=True)
class ThreadEdge:
    thread_id: str
    source_video_id: str
    target_video_id: str
    depth: int  # Profundidade do nó de origem onde a citação ocorreu
    same_channel: bool
    accepted: bool
    reason: ThreadEdgeReason


@dataclass(frozen=True)
class ThreadNodeTask:
    thread_id: str
    root_video_id: str
    parent_video_id: str | None
    video_id: str
    channel_id: str
    depth: int
    path: tuple[str, ...]


@dataclass(frozen=True)
class LessonEntry:
    video_id: str
    title: str
    module: str | None = None
    lesson_order: int | None = None
    playlist_index: int | None = None
    is_bonus: bool = False


@dataclass(frozen=True)
class MocData:
    course_slug: str
    course_title: str
    lessons: list[LessonEntry] = field(default_factory=list)
    bonus_items: list[LessonEntry] = field(default_factory=list)


def _lesson_sort_key(item: LessonEntry) -> tuple[int, int, str]:
    order = item.lesson_order if item.lesson_order is not None else 10**9
    p_idx = item.playlist_index if item.playlist_index is not None else 10**9
    return (order, p_idx, item.title.lower())


def build_moc_data(
    course_slug: str,
    course_title: str,
    entries: Iterable[LessonEntry],
) -> MocData:
    main_lessons: list[LessonEntry] = []
    bonus_lessons: list[LessonEntry] = []

    for entry in entries:
        if entry.is_bonus:
            bonus_lessons.append(entry)
        else:
            main_lessons.append(entry)

    return MocData(
        course_slug=course_slug,
        course_title=course_title,
        lessons=sorted(main_lessons, key=_lesson_sort_key),
        bonus_items=sorted(bonus_lessons, key=_lesson_sort_key),
    )


@dataclass
class ThreadTraversalResult:
    thread_id: str
    root_video_id: str
    max_depth: int
    processed_tasks: list[ThreadNodeTask] = field(default_factory=list)
    edges: list[ThreadEdge] = field(default_factory=list)
    visited: set[str] = field(default_factory=set)


@dataclass
class ThreadState:
    thread_id: str
    root_video_id: str
    root_channel_id: str
    max_depth: int
    visited: list[str] = field(default_factory=list)
    pending: list[ThreadNodeTask] = field(default_factory=list)
    processed_tasks: list[ThreadNodeTask] = field(default_factory=list)
    edges: list[ThreadEdge] = field(default_factory=list)
    completed: bool = False


class ThreadStateStore(Protocol):
    def load(self, thread_id: str) -> ThreadState | None: ...
    def save(self, state: ThreadState) -> None: ...


class JsonThreadStateStore:
    def __init__(self, state_dir: str | Path) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, thread_id: str) -> Path:
        safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in thread_id)
        return self.state_dir / f"thread_{safe_name}.json"

    def load(self, thread_id: str) -> ThreadState | None:
        path = self._path_for(thread_id)
        if not path.exists():
            return None

        raw = json.loads(path.read_text(encoding="utf-8"))
        return ThreadState(
            thread_id=raw["thread_id"],
            root_video_id=raw["root_video_id"],
            root_channel_id=raw["root_channel_id"],
            max_depth=int(raw["max_depth"]),
            visited=list(raw.get("visited", [])),
            pending=[
                ThreadNodeTask(
                    thread_id=item["thread_id"],
                    root_video_id=item["root_video_id"],
                    parent_video_id=item.get("parent_video_id"),
                    video_id=item["video_id"],
                    channel_id=item["channel_id"],
                    depth=int(item["depth"]),
                    path=tuple(item.get("path", [])),
                )
                for item in raw.get("pending", [])
            ],
            processed_tasks=[
                ThreadNodeTask(
                    thread_id=item["thread_id"],
                    root_video_id=item["root_video_id"],
                    parent_video_id=item.get("parent_video_id"),
                    video_id=item["video_id"],
                    channel_id=item["channel_id"],
                    depth=int(item["depth"]),
                    path=tuple(item.get("path", [])),
                )
                for item in raw.get("processed_tasks", [])
            ],
            edges=[
                ThreadEdge(
                    thread_id=edge["thread_id"],
                    source_video_id=edge["source_video_id"],
                    target_video_id=edge["target_video_id"],
                    depth=int(edge["depth"]),
                    same_channel=bool(edge["same_channel"]),
                    accepted=bool(edge["accepted"]),
                    reason=ThreadEdgeReason(edge["reason"]),
                )
                for edge in raw.get("edges", [])
            ],
            completed=bool(raw.get("completed", False)),
        )

    def save(self, state: ThreadState) -> None:
        target_path = self._path_for(state.thread_id)
        tmp_path = target_path.with_suffix(f"{target_path.suffix}.tmp")

        payload = {
            "thread_id": state.thread_id,
            "root_video_id": state.root_video_id,
            "root_channel_id": state.root_channel_id,
            "max_depth": state.max_depth,
            "visited": list(state.visited),
            "pending": [asdict(t) for t in state.pending],
            "processed_tasks": [asdict(t) for t in state.processed_tasks],
            "edges": [
                {
                    **asdict(e),
                    "reason": e.reason.value,
                }
                for e in state.edges
            ],
            "completed": state.completed,
        }

        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        with tmp_path.open("w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())

        os.replace(tmp_path, target_path)


def walk_same_channel_thread(
    *,
    thread_id: str,
    root_video_id: str,
    root_channel_id: str,
    max_depth: int,
    get_channel_id: Callable[[str], str | None],
    extract_cited_ids: Callable[[str], Iterable[str]],
    process_node: Callable[[ThreadNodeTask], None] | None = None,
) -> ThreadTraversalResult:
    if max_depth < 0:
        raise ValueError("max_depth deve ser >= 0")

    result = ThreadTraversalResult(
        thread_id=thread_id,
        root_video_id=root_video_id,
        max_depth=max_depth,
    )

    queue: list[ThreadNodeTask] = [
        ThreadNodeTask(
            thread_id=thread_id,
            root_video_id=root_video_id,
            parent_video_id=None,
            video_id=root_video_id,
            channel_id=root_channel_id,
            depth=0,
            path=(root_video_id,),
        )
    ]

    while queue:
        current = queue.pop(0)

        if current.video_id in result.visited:
            continue

        result.visited.add(current.video_id)
        result.processed_tasks.append(current)

        if process_node is not None:
            process_node(current)

        cited_ids = list(extract_cited_ids(current.video_id))

        # A decisão de gerar alvos com depth + 1 pertence ao chamador aqui
        if current.depth >= max_depth:
            for target_id in cited_ids:
                target_channel = get_channel_id(target_id)
                result.edges.append(
                    ThreadEdge(
                        thread_id=thread_id,
                        source_video_id=current.video_id,
                        target_video_id=target_id,
                        depth=current.depth,
                        same_channel=(target_channel == current.channel_id),
                        accepted=False,
                        reason=ThreadEdgeReason.ALCANCADA_PROF_MAX,
                    )
                )
            continue

        next_depth = current.depth + 1
        for target_id in cited_ids:
            if target_id == current.video_id:
                result.edges.append(
                    ThreadEdge(
                        thread_id=thread_id,
                        source_video_id=current.video_id,
                        target_video_id=target_id,
                        depth=current.depth,
                        same_channel=True,
                        accepted=False,
                        reason=ThreadEdgeReason.REF_CIRCULAR,
                    )
                )
                continue

            target_channel = get_channel_id(target_id)
            if target_channel != current.channel_id:
                result.edges.append(
                    ThreadEdge(
                        thread_id=thread_id,
                        source_video_id=current.video_id,
                        target_video_id=target_id,
                        depth=current.depth,
                        same_channel=False,
                        accepted=False,
                        reason=ThreadEdgeReason.CANAL_DIFERENTE,
                    )
                )
                continue

            if target_id in result.visited or target_id in current.path:
                result.edges.append(
                    ThreadEdge(
                        thread_id=thread_id,
                        source_video_id=current.video_id,
                        target_video_id=target_id,
                        depth=current.depth,
                        same_channel=True,
                        accepted=False,
                        reason=ThreadEdgeReason.JA_VISITADO,
                    )
                )
                continue

            result.edges.append(
                ThreadEdge(
                    thread_id=thread_id,
                    source_video_id=current.video_id,
                    target_video_id=target_id,
                    depth=current.depth,
                    same_channel=True,
                    accepted=True,
                    reason=ThreadEdgeReason.EM_FILA,
                )
            )
            queue.append(
                ThreadNodeTask(
                    thread_id=thread_id,
                    root_video_id=root_video_id,
                    parent_video_id=current.video_id,
                    video_id=target_id,
                    channel_id=current.channel_id,
                    depth=next_depth,
                    path=(*current.path, target_id),
                )
            )

    return result


def run_resumable_thread(
    *,
    store: ThreadStateStore,
    thread_id: str,
    root_video_id: str,
    root_channel_id: str,
    max_depth: int,
    get_channel_id: Callable[[str], str | None],
    extract_cited_ids: Callable[[str], Iterable[str]],
    process_node: Callable[[ThreadNodeTask], None] | None = None,
    save_every_node: bool = True,
) -> ThreadState:
    if max_depth < 0:
        raise ValueError("max_depth deve ser >= 0")

    state = store.load(thread_id)
    if state is None:
        state = ThreadState(
            thread_id=thread_id,
            root_video_id=root_video_id,
            root_channel_id=root_channel_id,
            max_depth=max_depth,
            pending=[
                ThreadNodeTask(
                    thread_id=thread_id,
                    root_video_id=root_video_id,
                    parent_video_id=None,
                    video_id=root_video_id,
                    channel_id=root_channel_id,
                    depth=0,
                    path=(root_video_id,),
                )
            ],
        )
        store.save(state)
    else:
        if max_depth > state.max_depth:
            state.max_depth = max_depth
            state.completed = False

    visited_set = set(state.visited)

    while state.pending:
        current = state.pending[0]

        if current.video_id in visited_set:
            state.pending.pop(0)
            if save_every_node:
                store.save(state)
            continue

        if process_node is not None:
            process_node(current)

        visited_set.add(current.video_id)
        state.visited = list(visited_set)
        state.processed_tasks.append(current)
        state.pending.pop(0)

        cited_ids = list(extract_cited_ids(current.video_id))

        if current.depth >= state.max_depth:
            for target_id in cited_ids:
                target_channel = get_channel_id(target_id)
                state.edges.append(
                    ThreadEdge(
                        thread_id=thread_id,
                        source_video_id=current.video_id,
                        target_video_id=target_id,
                        depth=current.depth,
                        same_channel=(target_channel == current.channel_id),
                        accepted=False,
                        reason=ThreadEdgeReason.ALCANCADA_PROF_MAX,
                    )
                )
        else:
            next_depth = current.depth + 1
            for target_id in cited_ids:
                if target_id == current.video_id:
                    state.edges.append(
                        ThreadEdge(
                            thread_id=thread_id,
                            source_video_id=current.video_id,
                            target_video_id=target_id,
                            depth=current.depth,
                            same_channel=True,
                            accepted=False,
                            reason=ThreadEdgeReason.REF_CIRCULAR,
                        )
                    )
                    continue

                target_channel = get_channel_id(target_id)
                if target_channel != current.channel_id:
                    state.edges.append(
                        ThreadEdge(
                            thread_id=thread_id,
                            source_video_id=current.video_id,
                            target_video_id=target_id,
                            depth=current.depth,
                            same_channel=False,
                            accepted=False,
                            reason=ThreadEdgeReason.CANAL_DIFERENTE,
                        )
                    )
                    continue

                if target_id in visited_set or target_id in current.path:
                    state.edges.append(
                        ThreadEdge(
                            thread_id=thread_id,
                            source_video_id=current.video_id,
                            target_video_id=target_id,
                            depth=current.depth,
                            same_channel=True,
                            accepted=False,
                            reason=ThreadEdgeReason.JA_VISITADO,
                        )
                    )
                    continue

                state.edges.append(
                    ThreadEdge(
                        thread_id=thread_id,
                        source_video_id=current.video_id,
                        target_video_id=target_id,
                        depth=current.depth,
                        same_channel=True,
                        accepted=True,
                        reason=ThreadEdgeReason.EM_FILA,
                    )
                )
                state.pending.append(
                    ThreadNodeTask(
                        thread_id=thread_id,
                        root_video_id=root_video_id,
                        parent_video_id=current.video_id,
                        video_id=target_id,
                        channel_id=current.channel_id,
                        depth=next_depth,
                        path=(*current.path, target_id),
                    )
                )

        if save_every_node:
            store.save(state)

    if not state.pending:
        state.completed = True
        store.save(state)

    return state


MOC_MARCADOR_INICIO = "<!-- pkm:moc:inicio -->"
MOC_MARCADOR_FIM = "<!-- pkm:moc:fim -->"
FIO_MARCADOR_INICIO = "<!-- pkm:fio:inicio -->"
FIO_MARCADOR_FIM = "<!-- pkm:fio:fim -->"


def substituir_bloco_marcado(
    texto_existente: str,
    marcador_inicio: str,
    marcador_fim: str,
    conteudo_interno: str,
) -> str:
    bloco = f"{marcador_inicio}\n{conteudo_interno.strip()}\n{marcador_fim}"

    idx_inicio = texto_existente.find(marcador_inicio)
    idx_fim = texto_existente.find(marcador_fim)

    if idx_inicio == -1 and idx_fim == -1:
        base = texto_existente.rstrip()
        return f"{base}\n\n{bloco}\n" if base else f"{bloco}\n"

    if idx_inicio == -1 or idx_fim == -1 or idx_fim < idx_inicio:
        raise ValueError("Marcadores de bloco inválidos ou incompletos.")

    fim_real = idx_fim + len(marcador_fim)
    antes = texto_existente[:idx_inicio].rstrip()
    depois = texto_existente[fim_real:].lstrip()

    partes = [p for p in (antes, bloco, depois) if p]
    return "\n\n".join(partes) + "\n"


def _formatar_linha_aula(item: LessonEntry, indice: int) -> str:
    prefixo_ordem = f"{item.lesson_order}" if item.lesson_order is not None else f"{indice}"
    modulo_tag = f" *(Módulo: {item.module})*" if item.module else ""
    return f"{prefixo_ordem}. [[{item.video_id}|{item.title}]]{modulo_tag}"


def renderizar_moc_markdown(moc: MocData) -> str:
    linhas: list[str] = [
        f"## {moc.course_title} (`{moc.course_slug}`)",
        "",
        f"- **Aulas principais:** {len(moc.lessons)}",
        f"- **Conteúdos bónus:** {len(moc.bonus_items)}",
        "",
        "### Aulas",
    ]

    if moc.lessons:
        for idx, aula in enumerate(moc.lessons, start=1):
            linhas.append(_formatar_linha_aula(aula, idx))
    else:
        linhas.append("- *(Sem aulas registadas)*")

    if moc.bonus_items:
        linhas.extend(["", "### Bónus e complementares"])
        for idx, bonus in enumerate(moc.bonus_items, start=1):
            linhas.append(_formatar_linha_aula(bonus, idx))

    return "\n".join(linhas)


def renderizar_bloco_fio_markdown(
    tarefa: ThreadNodeTask,
    arestas: Iterable[ThreadEdge],
    max_depth: int,
) -> str:
    caminho_str = " -> ".join(f"[[{vid}]]" for vid in tarefa.path)
    pai_str = f"[[{tarefa.parent_video_id}]]" if tarefa.parent_video_id else "*(raiz)*"

    linhas: list[str] = [
        "### Fio de meada (mesmo canal)",
        "",
        f"- **Fio:** `{tarefa.thread_id}`",
        f"- **Raiz:** [[{tarefa.root_video_id}]]",
        f"- **Vídeo pai:** {pai_str}",
        f"- **Camada (`depth`):** {tarefa.depth} / {max_depth}",
        f"- **Caminho:** {caminho_str}",
    ]

    arestas_do_no = [
        e for e in arestas if e.thread_id == tarefa.thread_id and e.source_video_id == tarefa.video_id
    ]

    if arestas_do_no:
        linhas.extend(["", "#### Citações detetadas neste vídeo"])
        for aresta in arestas_do_no:
            motivo = aresta.reason.value if hasattr(aresta.reason, "value") else str(aresta.reason)
            linhas.append(
                f"- [[{aresta.target_video_id}]] — `{motivo}` (camada {aresta.depth})"
            )
            
    return "\n".join(linhas)
    