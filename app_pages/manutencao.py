"""Página de manutenção do cofre: obras, cadeias de citações e revisão de entidades."""

from __future__ import annotations

from pathlib import Path
import math

import streamlit as st

import servicos
from analyzer import _resolver_caminhos_canonicalizacao
from canonicalizer import (
    atualizar_observacao_canonico,
    ler_entradas_canonicas,
    ler_historico_observacoes,
    ler_itens_revisao,
    norm,
    resolver_item_revisao,
    separar_e_corrigir_item_revisao,
)
from sincronizacao_obras_estado import (
    descrever_ultima_sincronizacao,
    resolver_caminho_estado_sincronizacao,
)
from ui_shared import (
    criar_vault_writer_app,
    inicializar_estado_app,
    obter_biblioteca_calibre,
    obter_catalogo_zotero_app,
    obter_vault_path,
    render_resumo_cofre,
    validar_cofre_ou_erro,
)
from vault.actualizar_fichas_obras import (
    DEFAULT_CRIAR_NOVAS_RECENTES,
    DEFAULT_DRY_RUN,
    DEFAULT_FALLBACK_DIAS,
    executar_sincronizacao_obras_padrao,
    formatar_resumo_sincronizacao_obras,
)

inicializar_estado_app()

vault_path = obter_vault_path()
aliases_path, decisoes_path, revisao_path = _resolver_caminhos_canonicalizacao(vault_path)
caminho_rev = Path(revisao_path)
itens_rev_pendentes = ler_itens_revisao(caminho_rev) if caminho_rev.exists() else []

# Valores estáveis (o rótulo da revisão inclui a contagem, que muda após cada decisão).
ROTULOS_TAREFA = {
    "obras": "Sincronizar obras",
    "cadeias": "Cadeias de citações",
    "revisao": (
        f"Revisão de entidades ({len(itens_rev_pendentes)})"
        if itens_rev_pendentes
        else "Revisão de entidades"
    ),
}

render_resumo_cofre()

tarefa = st.segmented_control(
    "Tarefa de manutenção",
    options=list(ROTULOS_TAREFA.keys()),
    format_func=lambda chave: ROTULOS_TAREFA[chave],
    default="obras",
    label_visibility="collapsed",
    key="manutencao_tarefa_segmented",
)

if tarefa is None:
    st.caption("Escolha uma tarefa acima.")
elif tarefa == "obras":
    estado_sync_path = resolver_caminho_estado_sincronizacao()
    ultima_sync_desc = descrever_ultima_sincronizacao(
        estado_sync_path, fallback_dias=DEFAULT_FALLBACK_DIAS
    )
    st.caption(f"Última sincronização: `{ultima_sync_desc}`")

    c_t1, c_t2 = st.columns(2)
    with c_t1:
        dry_run_obras = st.toggle(
            "Apenas simular (sem gravar)",
            value=DEFAULT_DRY_RUN,
            key="obras_dry_run_toggle",
        )
    with c_t2:
        criar_novas_obras = st.toggle(
            "Criar fichas de aquisições recentes",
            value=DEFAULT_CRIAR_NOVAS_RECENTES,
            key="obras_criar_novas_toggle",
        )

    with st.expander("Opções avançadas", icon=":material/tune:", expanded=False):
        fallback_dias_obras = int(
            st.number_input(
                "Janela inicial na primeira execução (dias)",
                min_value=1,
                max_value=365,
                value=DEFAULT_FALLBACK_DIAS,
                step=1,
                key="obras_fallback_dias_input",
            )
        )
        st.caption(f"Ficheiro de estado: `{estado_sync_path.as_posix()}`")

    rotulo_sync = "Simular sincronização" if dry_run_obras else "Sincronizar obras"
    if st.button(
        rotulo_sync,
        type="primary",
        icon=":material/sync:",
        width="stretch",
        key="obras_sincronizar_btn",
    ):
        if not validar_cofre_ou_erro(vault_path):
            st.stop()
        catalogo_zotero_atual = obter_catalogo_zotero_app()
        writer_obras = criar_vault_writer_app(
            vault_path,
            validar_links=bool(st.session_state["cfg_validar_links"]),
            biblioteca_calibre=obter_biblioteca_calibre(),
            catalogo_zotero=catalogo_zotero_atual,
        )
        resultado_sync, estado_efetivo = executar_sincronizacao_obras_padrao(
            writer_obras,
            catalogo_zotero=catalogo_zotero_atual,
            criar_novas_recentes=criar_novas_obras,
            fallback_dias=fallback_dias_obras,
            dry_run=dry_run_obras,
            caminho_estado=estado_sync_path,
        )
        resumo_sync = formatar_resumo_sincronizacao_obras(resultado_sync, estado_efetivo)
        rec = resultado_sync.reconciliacao
        eh_dry_run = resultado_sync.dry_run
        acao_alt = "Seria alterada" if eh_dry_run else "Alterada"
        acao_cri = "Seria criada" if eh_dry_run else "Criada"
        itens_detalhe = [
            {"Ação": acao_alt, "Ficheiro": nome} for nome in rec.fichas_alteradas
        ] + [
            {"Ação": acao_cri, "Ficheiro": nome} for nome in resultado_sync.fichas_criadas
        ]
        st.session_state["ultimo_resultado_obras"] = {
            "resumo": resumo_sync,
            "dry_run": eh_dry_run,
            "atualizadas": rec.atualizadas,
            "total_fichas": rec.total_fichas,
            "novas_criadas": resultado_sync.novas_criadas,
            "matches_calibre": rec.matches_calibre,
            "matches_zotero": rec.matches_zotero,
            "itens_detalhe": itens_detalhe,
        }

    dados_sync = st.session_state.get("ultimo_resultado_obras")
    if dados_sync:
        eh_dry_run = dados_sync["dry_run"]
        if eh_dry_run:
            st.info(dados_sync["resumo"], icon=":material/info:")
        else:
            st.success(dados_sync["resumo"], icon=":material/check_circle:")

        c1, c2, c3, c4 = st.columns(4)
        with c1:
            st.metric(
                "A alterar" if eh_dry_run else "Reconciliadas",
                f"{dados_sync['atualizadas']}/{dados_sync['total_fichas']}",
                border=True,
            )
        with c2:
            st.metric(
                "A criar" if eh_dry_run else "Novas criadas",
                dados_sync["novas_criadas"],
                border=True,
            )
        with c3:
            st.metric("Calibre", dados_sync["matches_calibre"], border=True)
        with c4:
            st.metric("Zotero", dados_sync["matches_zotero"], border=True)

        itens_detalhe = dados_sync["itens_detalhe"]
        titulo_expander = (
            "Detalhes das alterações simuladas"
            if eh_dry_run
            else "Detalhes de fichas alteradas e criadas"
        )
        with st.expander(titulo_expander, expanded=bool(itens_detalhe)):
            if itens_detalhe:
                st.dataframe(
                    itens_detalhe,
                    width="stretch",
                    hide_index=True,
                    alt="Lista de fichas de obras alteradas ou criadas na sincronização",
                )
            else:
                st.caption(
                    "Nenhuma alteração ou nova ficha seria criada nesta simulação."
                    if eh_dry_run
                    else "Sem alterações ou novas fichas nesta execução."
                )

elif tarefa == "cadeias":
    st.caption(
        "Atualiza a secção de cadeia reticular de vídeos citados nas notas já existentes no cofre (sem gastar quota LLM)."
    )
    col_prof, col_acao = st.columns([1.2, 2.0], vertical_alignment="bottom")
    with col_prof:
        profundidade = int(
            st.number_input(
                "Profundidade máxima",
                min_value=1,
                max_value=10,
                value=int(st.session_state["cfg_profundidade_citacoes"]),
                step=1,
                key="profundidade_citacoes_input",
                help="Número de níveis a incluir na árvore de vídeos citados.",
            )
        )
        st.session_state["cfg_profundidade_citacoes"] = profundidade
    with col_acao:
        if st.button(
            "Atualizar cadeias de citações",
            type="primary",
            icon=":material/hub:",
            width="stretch",
            key="atualizar_cadeias_btn",
        ):
            if not validar_cofre_ou_erro(vault_path):
                st.stop()
            stats_cad = servicos.atualizar_cadeias_citacoes(
                vault_path=vault_path,
                max_depth=profundidade,
            )
            st.success(
                f"Cadeias atualizadas: {stats_cad['atualizadas']} alterada(s) "
                f"({stats_cad['com_cadeia']}/{stats_cad['analisadas']} com nível ≥ 2).",
                icon=":material/check_circle:",
            )

else:

    def _assinatura_ficheiro(caminho: Path) -> tuple[str, int, int] | None:
        if not caminho.exists():
            return None
        stat = caminho.stat()
        return (str(caminho.resolve()), stat.st_mtime_ns, stat.st_size)

    @st.cache_data(max_entries=16, show_spinner=False)
    def _carregar_entradas_canonicas_cached(
        caminho_str: str, _mtime_ns: int, _size: int
    ) -> list:
        return ler_entradas_canonicas(caminho_str)

    @st.cache_data(max_entries=16, show_spinner=False)
    def _carregar_historico_observacoes_cached(
        caminho_str: str, _mtime_ns: int, _size: int
    ) -> list[dict]:
        return ler_historico_observacoes(caminho_str)

    @st.fragment
    def _render_revisao_fragment() -> None:
        itens_rev = ler_itens_revisao(caminho_rev) if caminho_rev.exists() else []

        rotulos_vista = {
            "pendentes": (
                f"Pendentes ({len(itens_rev)})" if itens_rev else "Pendentes"
            ),
            "canonicos": "Canónicos e observações",
        }
        vista_rev = st.segmented_control(
            "Vista de revisão de entidades",
            options=list(rotulos_vista.keys()),
            format_func=lambda chave: rotulos_vista[chave],
            default="pendentes",
            label_visibility="collapsed",
            key="revisao_entidades_vista_segmented",
        )

        if vista_rev == "canonicos":
            sig_aliases = _assinatura_ficheiro(Path(aliases_path))
            entradas_canon = (
                _carregar_entradas_canonicas_cached(*sig_aliases)
                if sig_aliases is not None
                else []
            )
            total_com_obs = sum(1 for e in entradas_canon if e.observacao)

            if not entradas_canon:
                st.info(
                    "Ainda não existem canónicos registados em `aliases.yaml`.",
                    icon=":material/info:",
                )
            else:
                tipos_disp = ["Todos"] + sorted({e.tipo for e in entradas_canon})
                c_tipo, c_busca, c_obs = st.columns([1.2, 2.2, 1.4], vertical_alignment="bottom")
                with c_tipo:
                    filtro_tipo = st.selectbox(
                        "Tipo",
                        options=tipos_disp,
                        key="canon_filtro_tipo",
                    )
                with c_busca:
                    filtro_texto = st.text_input(
                        "Pesquisar canónico, alias ou observação",
                        placeholder="Filtrar por nome, alias ou nota...",
                        key="canon_filtro_texto",
                    ).strip().casefold()
                with c_obs:
                    apenas_com_obs = st.toggle(
                        "Apenas com observação",
                        value=False,
                        key="canon_apenas_com_obs",
                    )

                filtradas = [
                    e
                    for e in entradas_canon
                    if (filtro_tipo == "Todos" or e.tipo == filtro_tipo)
                    and (not apenas_com_obs or bool(e.observacao))
                    and (
                        not filtro_texto
                        or filtro_texto in e.canonical.casefold()
                        or filtro_texto in e.observacao.casefold()
                        or any(filtro_texto in a.casefold() for a in e.aliases)
                    )
                ]

                por_pagina_canon = 30
                total_pags_canon = max(1, math.ceil(len(filtradas) / por_pagina_canon))
                pag_canon = int(st.session_state.get("canon_pagina_atual", 1))
                pag_canon = max(1, min(pag_canon, total_pags_canon))
                if total_pags_canon > 1:
                    c_pag_info, c_pag_sel = st.columns([3.0, 1.2], vertical_alignment="center")
                    with c_pag_info:
                        st.caption(
                            f"A mostrar {len(filtradas)} de {len(entradas_canon)} canónico(s) "
                            f"({total_com_obs} com observação) · Página {pag_canon}/{total_pags_canon}."
                        )
                    with c_pag_sel:
                        pag_canon = int(
                            st.number_input(
                                "Página",
                                min_value=1,
                                max_value=total_pags_canon,
                                value=pag_canon,
                                step=1,
                                label_visibility="collapsed",
                                key="canon_pagina_input",
                            )
                        )
                        st.session_state["canon_pagina_atual"] = pag_canon
                else:
                    st.caption(
                        f"A mostrar {len(filtradas)} de {len(entradas_canon)} canónico(s) "
                        f"({total_com_obs} com observação)."
                    )

                inicio_c = (pag_canon - 1) * por_pagina_canon
                pagina_canon = filtradas[inicio_c : inicio_c + por_pagina_canon]

                for idx_c, entrada in enumerate(pagina_canon, start=inicio_c):
                    with st.container(border=True):
                        col_info, col_edit = st.columns([4.2, 1.3], vertical_alignment="top")
                        with col_info:
                            st.markdown(f"**{entrada.tipo}**: `{entrada.canonical}`")
                            if entrada.aliases:
                                aliases_fmt = ", ".join(f"`{a}`" for a in entrada.aliases)
                                st.caption(f"Aliases: {aliases_fmt}")
                            if entrada.observacao:
                                st.markdown(f"> :material/notes: {entrada.observacao}")
                        with col_edit:
                            chave_c = f"{idx_c}_{entrada.tipo}_{entrada.canonical}"
                            rotulo_pop = (
                                "Editar nota" if entrada.observacao else "Adicionar nota"
                            )
                            with st.popover(
                                rotulo_pop,
                                icon=":material/note_alt:",
                                width="stretch",
                            ):
                                nova_obs = st.text_area(
                                    "Observação sobre esta norma canónica",
                                    value=entrada.observacao,
                                    placeholder="Ex.: Preferida forma Designação - SIGLA (PT-PT)...",
                                    height=100,
                                    on_change="ignore",
                                    key=f"canon_obs_area_{chave_c}",
                                )
                                if st.button(
                                    "Guardar observação",
                                    type="primary",
                                    icon=":material/save:",
                                    key=f"canon_obs_save_{chave_c}",
                                    width="stretch",
                                ):
                                    atualizar_observacao_canonico(
                                        aliases_path,
                                        decisoes_path,
                                        entrada.tipo,
                                        entrada.canonical,
                                        nova_obs,
                                    )
                                    st.toast(f"Observação guardada para {entrada.canonical}")
                                    st.rerun()

            sig_decisoes = _assinatura_ficheiro(Path(decisoes_path))
            historico_obs = (
                _carregar_historico_observacoes_cached(*sig_decisoes)
                if sig_decisoes is not None
                else []
            )
            with st.expander(
                f"Histórico de decisões com observação ({len(historico_obs)})",
                icon=":material/history:",
                expanded=False,
            ):
                if historico_obs:
                    linhas_hist = [
                        {
                            "Data": r.get("data", ""),
                            "Tipo": r.get("tipo", ""),
                            "Origem": r.get("raw", ""),
                            "Canónico": r.get("canonical", ""),
                            "Método": r.get("metodo", ""),
                            "Observação": r.get("observacao", ""),
                        }
                        for r in historico_obs
                    ]
                    st.dataframe(
                        linhas_hist,
                        width="stretch",
                        hide_index=True,
                        alt="Histórico cronológico de decisões de canonicalização com observações",
                    )
                else:
                    st.caption("Ainda não existem decisões com observações registadas.")
            return

        if not caminho_rev.exists():
            st.info(
                "Ainda não existem pares ambíguos detetados (`revisao.md` ainda não foi criado).",
                icon=":material/info:",
            )
            return

        conteudo_rev = caminho_rev.read_text(encoding="utf-8").strip()

        if itens_rev:
            st.caption(
                f"{len(itens_rev)} par(es) ambíguo(s) pendente(s). "
                "**Aprovar** mantém a designação da direita como canónica; "
                "**Inverter** promove a da esquerda a canónica (e migra os aliases); "
                "**Personalizar** funde ambas numa forma própria; "
                "**Separar** mantém ambas distintas; "
                "**Separar e corrigir** mantém-nas distintas corrigindo cada designação."
            )

            por_pagina_rev = 20
            total_pags_rev = max(1, math.ceil(len(itens_rev) / por_pagina_rev))
            pag_rev = int(st.session_state.get("rev_pagina_atual", 1))
            pag_rev = max(1, min(pag_rev, total_pags_rev))
            if total_pags_rev > 1:
                c_rp_info, c_rp_sel = st.columns([3.0, 1.2], vertical_alignment="center")
                with c_rp_info:
                    st.caption(
                        f"Página {pag_rev} de {total_pags_rev} ({por_pagina_rev} pares por página)."
                    )
                with c_rp_sel:
                    pag_rev = int(
                        st.number_input(
                            "Página pendentes",
                            min_value=1,
                            max_value=total_pags_rev,
                            value=pag_rev,
                            step=1,
                            label_visibility="collapsed",
                            key="rev_pagina_input",
                        )
                    )
                    st.session_state["rev_pagina_atual"] = pag_rev

            inicio_r = (pag_rev - 1) * por_pagina_rev
            pagina_rev = itens_rev[inicio_r : inicio_r + por_pagina_rev]

            for idx, item in enumerate(pagina_rev, start=inicio_r):
                with st.container(border=True):
                    st.markdown(f"**{item.tipo}**: `{item.raw}` → `{item.canonical}`")
                    if item.score is not None:
                        st.caption(f"Score: {item.score} · Método: {item.metodo}")

                    chave_base = f"{idx}_{item.tipo}_{item.raw}_{item.canonical}"
                    obs_item = st.text_input(
                        "Observação (opcional)",
                        placeholder="Observação opcional: razão da escolha da norma, sigla, PT-PT, etc.",
                        label_visibility="collapsed",
                        on_change="ignore",
                        key=f"rev_obs_{chave_base}",
                    )
                    with st.container(horizontal=True):
                        if st.button(
                            "Aprovar",
                            key=f"rev_aprovar_{chave_base}",
                            icon=":material/check:",
                            help=f"Manter `{item.canonical}` como canónico e guardar `{item.raw}` como alias.",
                        ):
                            resolver_item_revisao(
                                aliases_path,
                                decisoes_path,
                                caminho_rev,
                                item,
                                acao="aprovar",
                                observacao=obs_item,
                            )
                            st.toast(f"Fusão aprovada: {item.raw} → {item.canonical}")
                            st.rerun()

                        if st.button(
                            "Inverter",
                            key=f"rev_inverter_{chave_base}",
                            icon=":material/swap_horiz:",
                            help=f"Inverter sentido: promover `{item.raw}` a canónico e guardar `{item.canonical}` como alias.",
                        ):
                            resolver_item_revisao(
                                aliases_path,
                                decisoes_path,
                                caminho_rev,
                                item,
                                acao="inverter",
                                observacao=obs_item,
                            )
                            st.toast(f"Fusão invertida: {item.canonical} → {item.raw}")
                            st.rerun()

                        with st.popover(
                            "Personalizar",
                            icon=":material/edit:",
                            help="Definir manualmente a designação canónica final e fundir ambas como aliases.",
                        ):
                            novo_canonico = st.text_input(
                                "Designação canónica final",
                                value=item.raw,
                                on_change="ignore",
                                key=f"rev_custom_input_{chave_base}",
                            )
                            obs_custom = st.text_area(
                                "Observação (opcional)",
                                value=obs_item,
                                placeholder="Razão da criação/escolha desta norma canónica...",
                                height=80,
                                on_change="ignore",
                                key=f"rev_custom_obs_{chave_base}",
                            )
                            if st.button(
                                "Guardar canónico",
                                type="primary",
                                icon=":material/save:",
                                key=f"rev_custom_save_{chave_base}",
                                width="stretch",
                            ):
                                destino_limpo = novo_canonico.strip()
                                if not destino_limpo:
                                    st.warning("Indique uma designação canónica válida.")
                                else:
                                    resolver_item_revisao(
                                        aliases_path,
                                        decisoes_path,
                                        caminho_rev,
                                        item,
                                        acao="personalizar",
                                        canonico_personalizado=destino_limpo,
                                        observacao=obs_custom,
                                    )
                                    st.toast(f"Canónico definido: {destino_limpo}")
                                    st.rerun()

                        if st.button(
                            "Separar",
                            key=f"rev_rejeitar_{chave_base}",
                            icon=":material/close:",
                            help="Manter ambas as designações como entidades distintas.",
                        ):
                            resolver_item_revisao(
                                aliases_path,
                                decisoes_path,
                                caminho_rev,
                                item,
                                acao="rejeitar",
                                observacao=obs_item,
                            )
                            st.toast(f"Mantido separado: {item.raw}")
                            st.rerun()

                        with st.popover(
                            "Separar e corrigir",
                            icon=":material/call_split:",
                            help="Manter como duas entidades distintas e corrigir a designação (e observação) de cada uma.",
                        ):
                            st.caption(f"1.º termo original: `{item.raw}`")
                            novo_raw = st.text_input(
                                "Canónico do 1.º termo",
                                value=item.raw,
                                on_change="ignore",
                                key=f"rev_sep_raw_{chave_base}",
                            )
                            obs_raw = st.text_input(
                                "Observação do 1.º termo (opcional)",
                                value=obs_item,
                                placeholder="Razão da correção do 1.º termo...",
                                on_change="ignore",
                                key=f"rev_sep_obs_raw_{chave_base}",
                            )
                            st.divider()
                            st.caption(f"2.º termo original: `{item.canonical}`")
                            novo_exist = st.text_input(
                                "Canónico do 2.º termo",
                                value=item.canonical,
                                on_change="ignore",
                                key=f"rev_sep_exist_{chave_base}",
                            )
                            obs_exist = st.text_input(
                                "Observação do 2.º termo (opcional)",
                                value=obs_item,
                                placeholder="Razão da correção do 2.º termo...",
                                on_change="ignore",
                                key=f"rev_sep_obs_exist_{chave_base}",
                            )
                            if st.button(
                                "Guardar separados",
                                type="primary",
                                icon=":material/save:",
                                key=f"rev_sep_save_{chave_base}",
                                width="stretch",
                            ):
                                d1 = novo_raw.strip()
                                d2 = novo_exist.strip()
                                if not d1 or not d2:
                                    st.warning("Preencha ambas as designações canónicas.")
                                elif norm(d1) == norm(d2):
                                    st.warning(
                                        "As duas designações são equivalentes; use 'Personalizar' para fundi-las num único canónico."
                                    )
                                else:
                                    separar_e_corrigir_item_revisao(
                                        aliases_path,
                                        decisoes_path,
                                        caminho_rev,
                                        item,
                                        novo_canonico_raw=d1,
                                        novo_canonico_existente=d2,
                                        observacao_raw=obs_raw,
                                        observacao_existente=obs_exist,
                                    )
                                    st.toast(f"Separados e corrigidos: {d1} | {d2}")
                                    st.rerun()

            with st.expander("Ver revisao.md bruto", expanded=False):
                st.caption(f"Ficheiro: `{caminho_rev.resolve()}`")
                st.markdown(conteudo_rev)
        elif conteudo_rev:
            st.markdown(conteudo_rev)
        else:
            st.success(
                "Sem pares ambíguos pendentes em `revisao.md`.",
                icon=":material/check_circle:",
            )

    _render_revisao_fragment()
