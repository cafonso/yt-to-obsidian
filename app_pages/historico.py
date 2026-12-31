"""Página de consulta e pesquisa do histórico de vídeos integrados."""

from __future__ import annotations

import streamlit as st

import servicos
from ui_shared import (
    abrir_nota_no_obsidian,
    inicializar_estado_app,
    obter_vault_path,
    render_resumo_cofre,
    resolver_caminho_nota_historico,
)

inicializar_estado_app()

render_resumo_cofre()

vault_path = obter_vault_path()
caminho_hist = servicos.resolver_caminho_historico(vault_path)
historico = servicos.carregar_historico(caminho_hist)
estados_pipeline = servicos.listar_estados_pipeline(vault_path)
estados_por_id = {e.video_id: e for e in estados_pipeline}
resumo_pipeline = servicos.resumir_estados_pipeline(estados_pipeline)

VISTA_HISTORICO = "Histórico integrado"
VISTA_PIPELINE = "Estado do pipeline"

vista_ativa = st.segmented_control(
    "Vista",
    options=[VISTA_HISTORICO, VISTA_PIPELINE],
    default=VISTA_HISTORICO,
    selection_mode="single",
    label_visibility="collapsed",
    key="historico_vista_control",
) or VISTA_HISTORICO

if vista_ativa == VISTA_PIPELINE:
    if not estados_pipeline:
        st.info(
            "Ainda não existem estados de pipeline persistidos na cache deste cofre.",
            icon=":material/info:",
        )
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total", resumo_pipeline["total"])
        c2.metric("Concluídos", resumo_pipeline["concluidos"])
        c3.metric("Degradados", resumo_pipeline["degradados"])
        c4.metric(
            "Incompletos / Erro",
            resumo_pipeline["incompletos"] + resumo_pipeline["com_erro"],
        )

        @st.fragment
        def _render_pipeline_filtravel() -> None:
            col_pesq, col_est = st.columns([2.2, 1.0], vertical_alignment="bottom")
            with col_pesq:
                pesquisa_p = st.text_input(
                    "Pesquisar no estado do pipeline",
                    placeholder="Filtrar por título, ID ou mensagem de erro...",
                    key="pipeline_pesquisa_input",
                    label_visibility="collapsed",
                ).strip().lower()
            with col_est:
                filtro_est = st.selectbox(
                    "Estado",
                    options=["Todos", "Incompletos / Erro", "Degradados", "Concluídos"],
                    index=0,
                    key="pipeline_estado_select",
                    label_visibility="collapsed",
                )

            linhas_pipeline = []
            for e in estados_pipeline:
                if filtro_est == "Incompletos / Erro" and e.concluido:
                    continue
                if filtro_est == "Degradados" and not e.degradado:
                    continue
                if filtro_est == "Concluídos" and (not e.concluido or e.degradado):
                    continue

                titulo_e = e.titulo or "(sem título)"
                erro_e = e.erro_ultimo_passo or ""
                if pesquisa_p and not (
                    pesquisa_p in titulo_e.lower()
                    or pesquisa_p in e.video_id.lower()
                    or pesquisa_p in erro_e.lower()
                ):
                    continue

                passos_str = " → ".join(e.passos_concluidos) if e.passos_concluidos else "—"
                ts_str = (e.timestamp_ultima_execucao or "—")[:19].replace("T", " ")
                linhas_pipeline.append(
                    {
                        "Estado": servicos.classificar_estado_pipeline(e),
                        "ID": e.video_id,
                        "Título": titulo_e,
                        "Passos": passos_str,
                        "Próximo passo": e.passo_seguinte or "—",
                        "Último erro": erro_e or "—",
                        "Última execução": ts_str,
                    }
                )

            st.caption(
                f"A mostrar {len(linhas_pipeline)} de {len(estados_pipeline)} estado(s) do pipeline."
            )
            st.dataframe(
                linhas_pipeline,
                width="stretch",
                hide_index=True,
                key="pipeline_estados_tabela",
                alt="Estado persistido do pipeline por vídeo",
            )

        _render_pipeline_filtravel()
elif not historico:
    st.info(
        f"Ainda não existem vídeos registados em `{caminho_hist.name}`.",
        icon=":material/info:",
    )
else:
    registos_todos = [
        {
            "Ver": ":material/visibility: Ver",
            "Obsidian": ":material/open_in_new: Abrir",
            "Estado": servicos.classificar_estado_pipeline(estados_por_id.get(vid)),
            "ID": vid,
            "Título": info.get("titulo", "-"),
            "Canal": info.get("canal", "-"),
            "Data": info.get("data_leitura", "-"),
            "Tipo": info.get("tipo", "video"),
            "Nota": info.get("nota", "-"),
        }
        for vid, info in reversed(list(historico.items()))
    ]
    registos_por_id = {r["ID"]: r for r in registos_todos}

    def _ao_clicar_ver_nota(linhas_visiveis: list[dict[str, str]]) -> None:
        clique = st.session_state.get("historico_ver_btn")
        if not clique:
            return
        row_idx = clique["row"]
        if not isinstance(row_idx, int) or not (0 <= row_idx < len(linhas_visiveis)):
            return
        st.session_state["historico_preview_id"] = linhas_visiveis[row_idx]["ID"]

    def _ao_clicar_abrir_obsidian(
        linhas_visiveis: list[dict[str, str]],
        cofre_atual: str,
    ) -> None:
        clique = st.session_state.get("historico_abrir_btn")
        if not clique:
            return
        row_idx = clique["row"]
        if not isinstance(row_idx, int) or not (0 <= row_idx < len(linhas_visiveis)):
            return
        caminho_nota = resolver_caminho_nota_historico(
            linhas_visiveis[row_idx].get("Nota"),
            cofre_atual,
        )
        ok, mensagem = abrir_nota_no_obsidian(caminho_nota)
        st.session_state["historico_ultimo_aviso"] = None if ok else mensagem
        if ok:
            st.toast(mensagem, icon=":material/open_in_new:")

    @st.fragment
    def _render_historico_filtravel() -> None:
        tipos_disponiveis = sorted({r["Tipo"] for r in registos_todos})

        col_pesq, col_tipo = st.columns([2.2, 1.0], vertical_alignment="bottom")
        with col_pesq:
            pesquisa = st.text_input(
                "Pesquisar no histórico",
                placeholder="Filtrar por título, canal ou ID...",
                key="historico_pesquisa_input",
                label_visibility="collapsed",
            ).strip().lower()
        with col_tipo:
            filtro_tipo = st.selectbox(
                "Tipo",
                options=["Todos"] + tipos_disponiveis,
                index=0,
                key="historico_tipo_select",
                label_visibility="collapsed",
            )

        filtrados = registos_todos
        if filtro_tipo != "Todos":
            filtrados = [r for r in filtrados if r["Tipo"] == filtro_tipo]
        if pesquisa:
            filtrados = [
                r
                for r in filtrados
                if pesquisa in str(r["Título"]).lower()
                or pesquisa in str(r["Canal"]).lower()
                or pesquisa in str(r["ID"]).lower()
            ]

        aviso = st.session_state.pop("historico_ultimo_aviso", None)
        if aviso:
            st.warning(aviso, icon=":material/warning:")

        st.caption(
            f"A mostrar {len(filtrados)} de {len(registos_todos)} registo(s) · "
            "Use **Ver** para pré-visualizar abaixo ou **Obsidian** para abrir diretamente."
        )
        st.dataframe(
            filtrados,
            width="stretch",
            hide_index=True,
            key="historico_tabela",
            column_config={
                "Ver": st.column_config.ButtonColumn(
                    "Ver",
                    help="Pré-visualizar a nota abaixo",
                    type="tertiary",
                    width="small",
                    on_click=_ao_clicar_ver_nota,
                    args=(filtrados,),
                    key="historico_ver_btn",
                ),
                "Obsidian": st.column_config.ButtonColumn(
                    "Obsidian",
                    help="Abrir diretamente no Obsidian",
                    type="tertiary",
                    width="small",
                    on_click=_ao_clicar_abrir_obsidian,
                    args=(filtrados, vault_path),
                    key="historico_abrir_btn",
                ),
            },
            alt="Histórico de vídeos e conferências integrados no cofre Obsidian",
        )

        preview_id = st.session_state.get("historico_preview_id")
        registo = registos_por_id.get(preview_id) if preview_id else None
        if registo is not None:
            caminho_nota = resolver_caminho_nota_historico(registo.get("Nota"), vault_path)

            with st.container(border=True):
                with st.container(horizontal=True, vertical_alignment="center"):
                    st.subheader(str(registo["Título"]))
                    if st.button(
                        "Abrir no Obsidian",
                        icon=":material/open_in_new:",
                        type="primary",
                        key="historico_preview_abrir_obsidian",
                    ):
                        ok, mensagem = abrir_nota_no_obsidian(caminho_nota)
                        if ok:
                            st.toast(mensagem, icon=":material/open_in_new:")
                        else:
                            st.warning(mensagem, icon=":material/warning:")
                    if st.button(
                        "Fechar",
                        icon=":material/close:",
                        key="historico_preview_fechar",
                    ):
                        st.session_state.pop("historico_preview_id", None)
                        st.rerun()

                st.caption(
                    f"Canal: `{registo['Canal']}` · Data: `{registo['Data']}` · "
                    f"Nota: `{caminho_nota if caminho_nota else '-'}`"
                )

                estado_vid = estados_por_id.get(str(registo["ID"]))
                if estado_vid is not None:
                    passos_txt = (
                        " → ".join(estado_vid.passos_concluidos)
                        if estado_vid.passos_concluidos
                        else "nenhum"
                    )
                    resumo_est = (
                        f"Pipeline: **{servicos.classificar_estado_pipeline(estado_vid)}** · "
                        f"Passos: `{passos_txt}`"
                    )
                    if estado_vid.passo_seguinte:
                        resumo_est += f" · Próximo: `{estado_vid.passo_seguinte}`"
                    st.caption(resumo_est)
                    if estado_vid.erro_ultimo_passo:
                        st.warning(
                            f"Último erro registado: {estado_vid.erro_ultimo_passo}",
                            icon=":material/warning:",
                        )

                if caminho_nota is not None and caminho_nota.is_file():
                    try:
                        conteudo = caminho_nota.read_text(encoding="utf-8")
                    except OSError as exc:
                        st.error(f"Não foi possível ler a nota: {exc}", icon=":material/error:")
                    else:
                        with st.container(height=420, border=False):
                            st.markdown(conteudo)
                else:
                    st.warning(
                        "Ficheiro da nota não encontrado no disco.",
                        icon=":material/warning:",
                    )

    _render_historico_filtravel()
