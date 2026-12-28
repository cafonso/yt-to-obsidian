"""Menu interativo de terminal para o YouTube to Obsidian Knowledge Graph.

Isolado de `main.py` para manter o ponto de entrada CLI focado nos argumentos e
orquestração de comandos, preservando compatibilidade com `main.menu_interativo`.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Optional

import config


def executar_menu_interativo(
    main_mod: Any,
    vault_path: str,
    sem_cache: bool = False,
    so_cache: bool = False,
    biblioteca_calibre: Optional[config.BibliotecaCalibreConfig] = None,
    validar_links: bool = True,
    biblioteca_zotero: Optional[config.BibliotecaZoteroConfig] = None,
) -> None:
    """Executa o ciclo interativo de terminal usando as dependências de `main_mod`."""
    if not main_mod._validar_cofre(vault_path):
        raise SystemExit(f"ERRO: cofre inválido: {vault_path!r}")
    vault_path = str(Path(vault_path))

    bib_calibre = biblioteca_calibre or config.BIBLIOTECA_CALIBRE_PADRAO
    if bib_calibre is None:
        main_mod.logger.info("Calibre desativado: nenhuma biblioteca configurada.")

    cache = main_mod._criar_cache_local(vault_path, sem_cache=sem_cache, so_cache=so_cache)
    extrator = main_mod.YouTubeExtractor()
    analyzer = main_mod.VideoAnalyzer(vault_path=vault_path, cache=cache)

    if biblioteca_zotero is not None:
        bib_zotero: Optional[config.BibliotecaZoteroConfig] = biblioteca_zotero
        catalogo_zotero = main_mod._resolver_catalogo_zotero(bib_zotero.caminho)
    else:
        bib_zotero = (
            config.BIBLIOTECA_ZOTERO_PADRAO if getattr(config, "ZOTERO_ATIVADO", True) else None
        )
        catalogo_zotero = main_mod._resolver_catalogo_zotero()
    writer = main_mod.ObsidianVaultWriter(
        vault_path,
        validar_links=validar_links,
        biblioteca_calibre=bib_calibre,
        catalogo_zotero=catalogo_zotero,
    )

    while True:
        print("\n" + "=" * 50)
        print("🧠 YOUTUBE TO OBSIDIAN KNOWLEDGE GRAPH")
        print("=" * 50)
        print(f"📂 Cofre Atual: {os.path.abspath(vault_path)}")
        print(f"📚 Biblioteca Calibre: {bib_calibre.nome if bib_calibre else 'desativada'}")
        if bib_zotero is not None:
            zotero_label = f"{bib_zotero.nome} ({bib_zotero.caminho})"
        elif catalogo_zotero is not None:
            zotero_label = "ativa"
        else:
            zotero_label = "desativada"
        print(f"🔬 Base de dados Zotero: {zotero_label}")
        print("1. Processar 1 vídeo por URL (respeita histórico)")
        print("2. Processar lista de vídeos (lista_de_videos.txt)")
        print("3. Processar outro ficheiro de links")
        print("4. Mudar pasta do Vault do Obsidian")
        print("5. Ver fila de revisão de canonicalização (revisao.md)")
        print("6. Ver configuração da canonicalização")
        print("7. Ver / limpar cache local de respostas LLM")
        print("8. Mudar biblioteca do Calibre")
        print("9. Atualizar notas de Pessoas com catálogo Calibre")
        print("10. Sincronizar obras (Calibre + Zotero)")
        print("11. Processar coleção / playlist (MOC e vídeos)")
        print("12. Atualizar cadeia reticular de vídeos citados")
        print("13. Seguir fio de citações do mesmo canal (retomável)")
        print("14. Mudar base de dados do Zotero")
        print("0. Sair")
        print("=" * 50)

        opcao = input("Escolhe uma opção: ").strip()

        if opcao == "1":
            url = input("\nCola o link do YouTube: ").strip()
            if url:
                forcar_video = False
                video_id = main_mod.extrair_id_youtube(url)
                if video_id:
                    caminho_hist = main_mod._resolver_caminho_historico(vault_path)
                    historico = main_mod.carregar_historico(caminho_hist)
                    if video_id in historico:
                        titulo_antigo = historico[video_id].get("titulo", "Vídeo")
                        resp = input(
                            f"'{titulo_antigo}' já está no histórico. Reprocessar mesmo assim? [s/N]: "
                        ).strip().lower()
                        forcar_video = resp in ("s", "sim")
                main_mod.processar_um_video(
                    url,
                    extrator,
                    analyzer,
                    writer,
                    vault_path=vault_path,
                    forcar=forcar_video,
                )
        elif opcao == "2":
            main_mod.processar_ficheiro_lista(
                "lista_de_videos.txt", extrator, analyzer, writer, vault_path=vault_path
            )
        elif opcao == "3":
            caminho = input("\nNome do ficheiro de texto: ").strip()
            if caminho:
                main_mod.processar_ficheiro_lista(
                    caminho, extrator, analyzer, writer, vault_path=vault_path
                )
        elif opcao == "4":
            novo_vault = input("\nNovo caminho para a pasta do teu Vault do Obsidian: ").strip()
            if novo_vault:
                try:
                    main_mod.logger = main_mod.configurar_logging(novo_vault)
                    vault_path = novo_vault
                    writer = main_mod.ObsidianVaultWriter(
                        vault_path,
                        biblioteca_calibre=bib_calibre,
                        catalogo_zotero=catalogo_zotero,
                    )
                    cache = main_mod._criar_cache_local(vault_path, sem_cache=sem_cache, so_cache=so_cache)
                    if analyzer is not None:
                        analyzer.vault_path = Path(vault_path)
                        analyzer.cache = cache
                    print(f"✓ Caminho do Vault atualizado para: {os.path.abspath(vault_path)}")
                except FileNotFoundError as exc:
                    print(f"! Erro ao configurar o novo Vault: {exc}")
        elif opcao == "5":
            main_mod.mostrar_revisao_canonicalizacao(vault_path)
        elif opcao == "6":
            main_mod.mostrar_config_canonicalizacao(vault_path)
        elif opcao == "7":
            main_mod.mostrar_estatisticas_cache(cache)
            main_mod.limpar_cache_local(cache, confirmar=True)
        elif opcao == "8":
            conhecidas = config.BIBLIOTECAS_CALIBRE_CONHECIDAS
            if conhecidas:
                print("\nBibliotecas conhecidas:")
                for idx, bib in enumerate(conhecidas, start=1):
                    print(f"  {idx}. {bib.nome} ({bib.caminho})")
            else:
                print("\nℹ️ Nenhuma biblioteca Calibre configurada.")
            escolha = input(
                "\nNúmero, nome ou caminho da biblioteca Calibre (Enter mantém atual): "
            ).strip()
            if escolha:
                if escolha.isdigit() and 1 <= int(escolha) <= len(conhecidas):
                    bib_calibre = conhecidas[int(escolha) - 1]
                else:
                    bib_calibre = main_mod._resolver_biblioteca_calibre(escolha) or bib_calibre

                writer = main_mod.ObsidianVaultWriter(
                    vault_path,
                    validar_links=validar_links,
                    biblioteca_calibre=bib_calibre,
                    catalogo_zotero=catalogo_zotero,
                )
                if bib_calibre is not None:
                    print(f"✓ Biblioteca Calibre atualizada para: {bib_calibre.nome} ({bib_calibre.caminho})")
                else:
                    print("ℹ️ Calibre desativado.")
        elif opcao == "9":
            stats = writer.enriquecer_pessoas_existentes_calibre()
            print(
                f"✓ Pessoas verificadas: {stats['verificadas']} | "
                f"Com livros no Calibre: {stats['com_correspondencia']} | "
                f"Notas atualizadas: {stats['atualizadas']}"
            )
        elif opcao == "10":
            estado_path = main_mod.resolver_caminho_estado_sincronizacao()
            ultima_desc = main_mod.descrever_ultima_sincronizacao(
                estado_path, fallback_dias=main_mod.DEFAULT_FALLBACK_DIAS
            )
            print(f"\n🔄 Última sincronização: {ultima_desc} ({estado_path.as_posix()})")
            resp = input("Executar sincronização agora? [S/n]: ").strip().lower()
            if resp in ("n", "nao", "não"):
                print("Sincronização cancelada.")
            else:
                resultado, estado_efetivo = main_mod.executar_sincronizacao_obras_padrao(
                    writer, caminho_estado=estado_path
                )
                ha_alteracoes = bool(
                    resultado.reconciliacao.fichas_alteradas or resultado.fichas_criadas
                )
                print(
                    main_mod.formatar_resumo_sincronizacao_obras(
                        resultado,
                        estado_efetivo,
                        incluir_ficheiros=ha_alteracoes,
                    )
                )
        elif opcao == "11":
            url_col = input("\nCola o link da playlist/coleção do YouTube: ").strip()
            if not url_col or not main_mod._url_tem_playlist(url_col):
                print("⚠️ URL inválido ou sem referência a playlist (`list=...`).")
                continue

            tipo_raw = (
                input("Tipo de coleção [playlist/disciplina/serie] (por omissão: playlist): ")
                .strip()
                .lower()
            )
            tipo_col = tipo_raw if tipo_raw in ("playlist", "disciplina", "serie") else "playlist"
            nome_col = input("Nome da coleção (Enter para usar o da playlist): ").strip() or None
            codigo_col = input("Código da pasta (Enter para omitir, ex.: SO2026): ").strip() or None
            prefixo_col = input("Prefixo dos itens (Enter para omitir, ex.: Lição): ").strip() or None

            bonus_raw = input("Últimos N itens como bónus (por omissão: 0): ").strip()
            bonus_col = int(bonus_raw) if bonus_raw.isdigit() else 0
            rotulo_col = "Bónus"
            if bonus_col > 0:
                rotulo_col = input("Rótulo dos bónus (por omissão: Bónus): ").strip() or "Bónus"

            tags_raw = input("Tags extra separadas por espaços/vírgulas (Enter para omitir): ").strip()
            tags_col = [t.strip() for t in tags_raw.replace(",", " ").split() if t.strip()] or None

            proc_resp = input("Processar vídeos individuais após gerar o MOC? [s/N]: ").strip().lower()
            proc_videos = proc_resp in ("s", "sim")

            saltar_bonus_col = False
            max_videos_col = None
            if proc_videos:
                if bonus_col > 0:
                    saltar_resp = input("Saltar itens bónus? [s/N]: ").strip().lower()
                    saltar_bonus_col = saltar_resp in ("s", "sim")
                max_raw = input("Máximo de vídeos nesta sessão (Enter para todos): ").strip()
                if max_raw.isdigit() and int(max_raw) > 0:
                    max_videos_col = int(max_raw)

            try:
                main_mod.processar_colecao(
                    url_col,
                    extrator,
                    analyzer,
                    writer,
                    tipo_colecao=tipo_col,
                    nome_colecao=nome_col,
                    codigo_pasta=codigo_col,
                    prefixo_item=prefixo_col,
                    bonus_ultimos=bonus_col,
                    rotulo_bonus=rotulo_col,
                    tags_extra=tags_col,
                    processar_videos=proc_videos,
                    saltar_bonus=saltar_bonus_col,
                    max_videos=max_videos_col,
                    vault_path=vault_path,
                )
            except Exception as exc:
                print(f"❌ Erro ao processar a coleção: {exc}")
        elif opcao == "12":
            prof_raw = input(
                f"\nProfundidade máxima da cadeia de citações (por omissão: {config.PROFUNDIDADE_CITACOES_PADRAO}): "
            ).strip()
            prof = (
                int(prof_raw)
                if prof_raw.isdigit()
                else config.PROFUNDIDADE_CITACOES_PADRAO
            )
            stats_cad = main_mod.atualizar_cadeias_citacoes(
                vault_path=vault_path,
                max_depth=prof,
                writer=writer,
            )
            print(
                f"✓ Notas analisadas: {stats_cad['analisadas']} | "
                f"Com cadeia (nível ≥ 2): {stats_cad['com_cadeia']} | "
                f"Atualizadas: {stats_cad['atualizadas']}"
            )
        elif opcao == "13":
            url_fio = input("\nCola o link do vídeo raiz do YouTube: ").strip()
            if not url_fio or not main_mod.extrair_id_youtube(url_fio):
                print("⚠️ URL de vídeo YouTube inválido.")
                continue
            prof_raw = input(
                f"Profundidade máxima (por omissão: {config.PROFUNDIDADE_CITACOES_PADRAO}): "
            ).strip()
            prof_fio = (
                int(prof_raw)
                if prof_raw.isdigit()
                else config.PROFUNDIDADE_CITACOES_PADRAO
            )
            max_raw = input("Máximo de novos vídeos nesta sessão (Enter para todos): ").strip()
            max_fio = int(max_raw) if max_raw.isdigit() and int(max_raw) > 0 else None
            try:
                estado_fio = main_mod.processar_fio_mesmo_canal(
                    url_fio,
                    extrator,
                    analyzer,
                    writer,
                    max_depth=prof_fio,
                    max_videos=max_fio,
                    vault_path=vault_path,
                )
                print(
                    f"✓ Fio concluído: {estado_fio.completed} | "
                    f"Visitados: {len(estado_fio.visited)} | "
                    f"Pendentes: {len(estado_fio.pending)}"
                )
            except Exception as exc:
                print(f"❌ Erro ao seguir fio de citações: {exc}")
        elif opcao == "14":
            conhecidas_zot = getattr(config, "BIBLIOTECAS_ZOTERO_CONHECIDAS", [])
            if conhecidas_zot:
                print("\nBases de dados Zotero conhecidas:")
                for idx, bib in enumerate(conhecidas_zot, start=1):
                    print(f"  {idx}. {bib.nome} ({bib.caminho})")
            else:
                print("\nℹ️ Nenhuma base de dados Zotero configurada.")
            escolha = input(
                "\nNúmero, nome, caminho da pasta/zotero.sqlite ou 'desativado' (Enter mantém atual): "
            ).strip()
            if escolha:
                if escolha.casefold() in {"desativado", "desativada", "none", "off", "nenhum", "nenhuma"}:
                    bib_zotero = None
                    catalogo_zotero = None
                elif escolha.isdigit() and 1 <= int(escolha) <= len(conhecidas_zot):
                    bib_zotero = conhecidas_zot[int(escolha) - 1]
                    catalogo_zotero = main_mod._resolver_catalogo_zotero(bib_zotero.caminho)
                else:
                    nova_bib = main_mod._resolver_biblioteca_zotero(escolha)
                    if nova_bib is not None:
                        bib_zotero = nova_bib
                        catalogo_zotero = main_mod._resolver_catalogo_zotero(bib_zotero.caminho)
                    else:
                        print(f"⚠️ Base de dados Zotero não encontrada: {escolha}")
                        continue

                writer = main_mod.ObsidianVaultWriter(
                    vault_path,
                    validar_links=validar_links,
                    biblioteca_calibre=bib_calibre,
                    catalogo_zotero=catalogo_zotero,
                )
                if bib_zotero is not None:
                    qtd_itens = len(getattr(catalogo_zotero, "entradas", []) or [])
                    print(
                        f"✓ Base de dados Zotero atualizada para: {bib_zotero.nome} "
                        f"({bib_zotero.caminho}) — {qtd_itens} itens."
                    )
                else:
                    print("ℹ️ Zotero desativado.")
        elif opcao == "0":
            print("\nAté breve!")
            break
        else:
            print("Opção inválida.")
