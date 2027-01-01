import pytest

from pkm_grouping_threads import (
    JsonThreadStateStore,
    LessonEntry,
    MOC_MARCADOR_FIM,
    MOC_MARCADOR_INICIO,
    ThreadEdge,
    ThreadEdgeReason,
    ThreadNodeTask,
    build_moc_data,
    renderizar_bloco_fio_markdown,
    renderizar_moc_markdown,
    run_resumable_thread,
    substituir_bloco_marcado,
    walk_same_channel_thread,
)


def test_thread_walker_respects_max_depth_and_same_channel():
    channels = {
        "v1": "ch_main",
        "v2": "ch_main",
        "v3": "ch_main",
        "v4": "ch_main",
        "ext": "ch_other",
    }
    citations = {
        "v1": ["v2", "ext", "v1"],
        "v2": ["v3"],
        "v3": ["v4"],
        "v4": [],
    }

    res = walk_same_channel_thread(
        thread_id="t_1",
        root_video_id="v1",
        root_channel_id="ch_main",
        max_depth=2,
        get_channel_id=lambda vid: channels.get(vid),
        extract_cited_ids=lambda vid: citations.get(vid, []),
    )

    processed_depths = [(t.video_id, t.depth, t.parent_video_id) for t in res.processed_tasks]
    assert processed_depths == [
        ("v1", 0, None),
        ("v2", 1, "v1"),
        ("v3", 2, "v2"),
    ]
    assert any(e.target_video_id == "v4" and e.reason == "alcancada_prof_max" for e in res.edges)
    assert any(e.target_video_id == "ext" and e.reason == "canal_diferente" for e in res.edges)
    assert any(e.target_video_id == "v1" and e.reason == "ref_circular" for e in res.edges)


def test_thread_walker_avoids_cycles():
    channels = {"a": "ch_1", "b": "ch_1"}
    citations = {"a": ["b"], "b": ["a"]}

    res = walk_same_channel_thread(
        thread_id="t_cycle",
        root_video_id="a",
        root_channel_id="ch_1",
        max_depth=5,
        get_channel_id=lambda vid: channels.get(vid),
        extract_cited_ids=lambda vid: citations.get(vid, []),
    )

    assert [t.video_id for t in res.processed_tasks] == ["a", "b"]
    assert any(e.source_video_id == "b" and e.target_video_id == "a" and e.reason == "ja_visitado" for e in res.edges)


def test_build_moc_data_separates_and_sorts_bonus():
    moc = build_moc_data(
        course_slug="ddia-notes",
        course_title="Designing Data-Intensive Applications",
        entries=[
            LessonEntry(video_id="b1", title="Bonus Q&A", lesson_order=1, is_bonus=True),
            LessonEntry(video_id="l2", title="Cap. 2", lesson_order=2),
            LessonEntry(video_id="l1", title="Cap. 1", lesson_order=1),
        ],
    )

    assert [x.video_id for x in moc.lessons] == ["l1", "l2"]
    assert [x.video_id for x in moc.bonus_items] == ["b1"]
    


def test_substituir_bloco_marcado_e_idempotente():
    inicial = "# Nota manual\n\nTexto que deve ficar intacto.\n"

    primeira = substituir_bloco_marcado(
        inicial,
        MOC_MARCADOR_INICIO,
        MOC_MARCADOR_FIM,
        "### Aulas\n1. [[v1|Aula 1]]",
    )
    assert "Texto que deve ficar intacto." in primeira
    assert primeira.count(MOC_MARCADOR_INICIO) == 1
    assert primeira.count(MOC_MARCADOR_FIM) == 1

    segunda = substituir_bloco_marcado(
        primeira,
        MOC_MARCADOR_INICIO,
        MOC_MARCADOR_FIM,
        "### Aulas\n1. [[v1|Aula 1]]\n2. [[v2|Aula 2]]",
    )
    assert segunda.count(MOC_MARCADOR_INICIO) == 1
    assert "[[v2|Aula 2]]" in segunda
    assert "Texto que deve ficar intacto." in segunda


def test_renderizar_moc_coloca_bonus_no_fim():
    moc = build_moc_data(
        course_slug="curso-teste",
        course_title="Curso de Teste",
        entries=[
            LessonEntry(video_id="b1", title="Extra", lesson_order=1, is_bonus=True),
            LessonEntry(video_id="a1", title="Introdução", lesson_order=1),
        ],
    )

    md = renderizar_moc_markdown(moc)
    pos_aulas = md.index("### Aulas")
    pos_bonus = md.index("### Bónus e complementares")
    pos_intro = md.index("[[a1|Introdução]]")
    pos_extra = md.index("[[b1|Extra]]")

    assert pos_aulas < pos_intro < pos_bonus < pos_extra


def test_renderizar_bloco_fio_inclui_contexto_e_motivos():
    tarefa = ThreadNodeTask(
        thread_id="fio_1",
        root_video_id="v1",
        parent_video_id="v1",
        video_id="v2",
        channel_id="ch_1",
        depth=1,
        path=("v1", "v2"),
    )
    arestas = [
        ThreadEdge(
            thread_id="fio_1",
            source_video_id="v2",
            target_video_id="v3",
            depth=1,
            same_channel=True,
            accepted=True,
            reason="em_fila",
        )
    ]

    bloco = renderizar_bloco_fio_markdown(tarefa, arestas, max_depth=2)
    assert "**Camada (`depth`):** 1 / 2" in bloco
    assert "[[v1]] -> [[v2]]" in bloco
    assert "[[v3]] — `em_fila` (camada 1)" in bloco


def test_travessia_retomavel_persiste_e_retoma_apos_falha(tmp_path):
    store = JsonThreadStateStore(tmp_path)
    canais = {
        "v1": "ch_main",
        "v2": "ch_main",
        "v3": "ch_main",
        "v4": "ch_main",
        "ext": "ch_other",
    }
    citacoes = {
        "v1": ["v2", "ext", "v1"],
        "v2": ["v3"],
        "v3": ["v4"],
        "v4": [],
    }

    tentativas_v2 = 0

    def processar_no(tarefa: ThreadNodeTask) -> None:
        nonlocal tentativas_v2
        if tarefa.video_id == "v2" and tentativas_v2 == 0:
            tentativas_v2 += 1
            raise RuntimeError("falha simulada no v2")

    # 1.ª execução: processa v1, falha em v2 e mantém v2 na fila pendente
    with pytest.raises(RuntimeError, match="falha simulada no v2"):
        run_resumable_thread(
            store=store,
            thread_id="fio_retoma_1",
            root_video_id="v1",
            root_channel_id="ch_main",
            max_depth=2,
            get_channel_id=lambda vid: canais.get(vid),
            extract_cited_ids=lambda vid: citacoes.get(vid, []),
            process_node=processar_no,
        )

    estado_intermedio = store.load("fio_retoma_1")
    assert estado_intermedio is not None
    assert estado_intermedio.completed is False
    assert [t.video_id for t in estado_intermedio.processed_tasks] == ["v1"]
    assert [t.video_id for t in estado_intermedio.pending] == ["v2"]

    # 2.ª execução: retoma a partir do disco e conclui até max_depth=2
    estado_final = run_resumable_thread(
        store=store,
        thread_id="fio_retoma_1",
        root_video_id="v1",
        root_channel_id="ch_main",
        max_depth=2,
        get_channel_id=lambda vid: canais.get(vid),
        extract_cited_ids=lambda vid: citacoes.get(vid, []),
        process_node=processar_no,
    )

    assert estado_final.completed is True
    assert estado_final.pending == []
    assert [(t.video_id, t.depth) for t in estado_final.processed_tasks] == [
        ("v1", 0),
        ("v2", 1),
        ("v3", 2),
    ]
    assert any(
        e.target_video_id == "v4" and e.reason == ThreadEdgeReason.ALCANCADA_PROF_MAX
        for e in estado_final.edges
    )
    assert any(
        e.target_video_id == "ext" and e.reason == ThreadEdgeReason.CANAL_DIFERENTE
        for e in estado_final.edges
    )
    assert any(
        e.target_video_id == "v1" and e.reason == ThreadEdgeReason.REF_CIRCULAR
        for e in estado_final.edges
    )


def test_processar_fio_mesmo_canal_respeita_canal_e_retoma(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import servicos as servicos_mod

    vault = tmp_path / "Vault"
    (vault / "Videos").mkdir(parents=True)

    meta_por_id = {
        "vidROOT0001": {
            "canal_id": "ch_discover",
            "descricao": "Veja https://www.youtube.com/watch?v=vidSAME0002 e https://youtu.be/vidOUTR0003",
        },
        "vidSAME0002": {
            "canal_id": "ch_discover",
            "descricao": "Continuação de https://www.youtube.com/watch?v=vidROOT0001",
        },
        "vidOUTR0003": {
            "canal_id": "ch_outro",
            "descricao": "",
        },
    }

    class FakeExtractor:
        def obter_metadados(self, url):
            vid = url.split("v=")[-1]
            return meta_por_id[vid]

    processados: list[str] = []

    def _fake_processar_um_video(url, *args, **kwargs):
        processados.append(url.split("v=")[-1])
        return True

    monkeypatch.setattr(servicos_mod, "processar_um_video", _fake_processar_um_video)
    writer = SimpleNamespace(vault_path=vault, pasta_videos=vault / "Videos")

    # 1.ª execução com limite de 1 vídeo: processa raiz e deixa vidSAME0002 pendente
    est1 = servicos_mod.processar_fio_mesmo_canal(
        "https://www.youtube.com/watch?v=vidROOT0001",
        FakeExtractor(),
        SimpleNamespace(),
        writer,
        max_depth=2,
        max_videos=1,
        vault_path=vault,
    )
    assert processados == ["vidROOT0001"]
    assert est1.completed is False
    assert [t.video_id for t in est1.pending] == ["vidSAME0002"]

    # 2.ª execução sem limite: retoma e processa apenas vidSAME0002 (ignora ch_outro)
    est2 = servicos_mod.processar_fio_mesmo_canal(
        "https://www.youtube.com/watch?v=vidROOT0001",
        FakeExtractor(),
        SimpleNamespace(),
        writer,
        max_depth=2,
        vault_path=vault,
    )
    assert processados == ["vidROOT0001", "vidSAME0002"]
    assert est2.completed is True
    assert est2.pending == []
    assert any(
        e.target_video_id == "vidOUTR0003" and e.reason == ThreadEdgeReason.CANAL_DIFERENTE
        for e in est2.edges
    )


def test_processar_fio_mesmo_canal_faz_pausa_apenas_entre_videos_novos(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import servicos as servicos_mod

    vault = tmp_path / "Vault"
    (vault / "Videos").mkdir(parents=True)

    # vidSKIP0002 já existe no histórico e deve ser saltado sem provocar pausa
    servicos_mod.gravar_historico(
        {"vidSKIP0002": {"titulo": "Já existe", "canal": "ch_tp"}},
        servicos_mod.resolver_caminho_historico(vault),
    )

    meta_por_id = {
        "vidROOT0001": {
            "canal_id": "ch_tp",
            "descricao": (
                "Ver https://www.youtube.com/watch?v=vidSKIP0002 "
                "e https://www.youtube.com/watch?v=vidNOVO0003"
            ),
        },
        "vidSKIP0002": {"canal_id": "ch_tp", "descricao": ""},
        "vidNOVO0003": {"canal_id": "ch_tp", "descricao": ""},
    }

    class FakeExtractor:
        def obter_metadados(self, url):
            return meta_por_id[url.split("v=")[-1]]

    processados: list[str] = []
    pausas: list[float] = []

    def _fake_processar_um_video(url, *args, **kwargs):
        vid = url.split("v=")[-1]
        if vid == "vidSKIP0002":
            return False
        processados.append(vid)
        return True

    monkeypatch.setattr(servicos_mod, "processar_um_video", _fake_processar_um_video)
    writer = SimpleNamespace(vault_path=vault, pasta_videos=vault / "Videos")

    estado = servicos_mod.processar_fio_mesmo_canal(
        "https://www.youtube.com/watch?v=vidROOT0001",
        FakeExtractor(),
        SimpleNamespace(),
        writer,
        max_depth=2,
        vault_path=vault,
        pausa_entre_videos=120.0,
        sleep_fn=pausas.append,
    )

    assert estado.completed is True
    assert processados == ["vidROOT0001", "vidNOVO0003"]
    # Apenas 1 pausa: antes de vidNOVO0003 (nem antes da raiz, nem antes do saltado, nem no fim)
    assert pausas == [120.0]