"""Página de manutenção do cofre: obras, cadeias de citações e revisão de entidades."""

from __future__ import annotations

from pathlib import Path

import streamlit as st

import servicos
from analyzer import _resolver_caminhos_canonicalizacao
from canonicalizer import ler_itens_revisao, resolver_item_revisao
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

    @st.fragment
    def _render_revisao_fragment() -> None:
        if not caminho_rev.exists():
            st.info(
                "Ainda não existem pares ambíguos detetados (`revisao.md` ainda não foi criado).",
                icon=":material/info:",
            )
            return

        itens_rev = ler_itens_revisao(caminho_rev)
        conteudo_rev = caminho_rev.read_text(encoding="utf-8").strip()

        if itens_rev:
            st.caption(
                f"{len(itens_rev)} par(es) ambíguo(s) pendente(s). "
                "Aprovar grava em `aliases.yaml`; manter separado regista como entidade distinta."
            )
            for idx, item in enumerate(itens_rev):
                with st.container(border=True):
                    col_txt, col_ok, col_sep = st.columns(
                        [3.2, 1.1, 1.2], vertical_alignment="center"
                    )
                    with col_txt:
                        st.markdown(f"**{item.tipo}**: `{item.raw}` → `{item.canonical}`")
                        if item.score is not None:
                            st.caption(f"Score: {item.score} · Método: {item.metodo}")
                    with col_ok:
                        if st.button(
                            "Aprovar",
                            key=f"rev_aprovar_{idx}_{item.tipo}_{item.raw}",
                            icon=":material/check:",
                            width="stretch",
                        ):
                            resolver_item_revisao(
                                aliases_path, decisoes_path, caminho_rev, item, acao="aprovar"
                            )
                            st.toast(f"Fusão aprovada: {item.raw} → {item.canonical}")
                            st.rerun()
                    with col_sep:
                        if st.button(
                            "Separar",
                            key=f"rev_rejeitar_{idx}_{item.tipo}_{item.raw}",
                            icon=":material/close:",
                            width="stretch",
                        ):
                            resolver_item_revisao(
                                aliases_path, decisoes_path, caminho_rev, item, acao="rejeitar"
                            )
                            st.toast(f"Mantido separado: {item.raw}")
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
