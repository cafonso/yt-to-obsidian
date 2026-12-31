from __future__ import annotations

# vault\core.py
import logging
import os
import re
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

if TYPE_CHECKING:
    from zotero_catalogo import CatalogoZotero

import config
from models import (
    AgendaScout,
    AnaliseVideo,
    ArtefactoIA,
    ObraCitada,
    PalestraAnalise,
    PessoaMencionada,
    SessaoScout,
    VideoCitado,
)
from utils import (
    eh_nome_valido_pessoa,
    eh_organizacao,
    verificar_link_ativo as verificar_link_ativo,
)
from vault.markdown_utils import (
    _RESERVADOS_WINDOWS as _RESERVADOS_WINDOWS,
    _SECCOES_GERADAS_PADRAO as _SECCOES_GERADAS_PADRAO,
    _SECCOES_MOC_GERADAS as _SECCOES_MOC_GERADAS,
    _correr_async as _correr_async,
    _escapar_yaml_str as _escapar_yaml_str,
    _extrair_conteudo_preexistente as _extrair_conteudo_preexistente,
    _extrair_marcador_sequencia as _extrair_marcador_sequencia,
    _extrair_seccoes_manuais as _extrair_seccoes_manuais,
    _finalizar_nome_ficheiro as _finalizar_nome_ficheiro,
    _obter_verificador_link as _obter_verificador_link,
    _sanitizar_blockquote as _sanitizar_blockquote,
    _sanitizar_nome_obsidian as _sanitizar_nome_obsidian,
    _sanitizar_til_conteudo as _sanitizar_til_conteudo,
    _validar_lista_recursos_async as _validar_lista_recursos_async,
    _yaml_lista as _yaml_lista,
    limpar_nome_ficheiro as limpar_nome_ficheiro,
    validar_recursos_externos as validar_recursos_externos,
)

logger = logging.getLogger("yt_obsidian")


class ObsidianVaultWriter:
    """Orquestrador central de escrita no Obsidian, delegando por domínio para especialistas."""

    def __init__(
        self,
        vault_path: str = config.DEFAULT_VAULT_PATH,
        validar_links: bool = True,
        biblioteca_calibre: Optional[config.BibliotecaCalibreConfig] = None,
        catalogo_zotero: Optional[CatalogoZotero] = None,
    ):
        from vault.canais import CanaisWriter
        from vault.conferencias import ConferenciasWriter
        from vault.diario import DiarioWriter
        from vault.entidades import EntidadesWriter
        from vault.videos import VideosWriter

        self.vault_path = Path(vault_path)
        self.validar_links = validar_links
        self.biblioteca_calibre = biblioteca_calibre or config.BIBLIOTECA_CALIBRE_PADRAO
        self.pasta_videos = self.vault_path / config.PASTA_VIDEOS
        self.pasta_pessoas = self.vault_path / config.PASTA_PESSOAS
        self.pasta_livros = self.vault_path / config.PASTA_LIVROS
        self.pasta_temas = self.vault_path / config.PASTA_TEMAS
        self.pasta_artefactos = self.vault_path / config.PASTA_ARTEFACTOS
        self.pasta_organizacoes = self.vault_path / config.PASTA_ORGANIZACOES

        self.catalogo_zotero = catalogo_zotero

        for pasta in [
            self.pasta_videos,
            self.pasta_pessoas,
            self.pasta_livros,
            self.pasta_temas,
            self.pasta_artefactos,
            self.pasta_organizacoes,
        ]:
            pasta.mkdir(parents=True, exist_ok=True)

        self.entidades = EntidadesWriter(self)
        self.videos = VideosWriter(self)
        self.conferencias = ConferenciasWriter(self)
        self.canais = CanaisWriter(self)
        self.diario = DiarioWriter(self)

        logger.info(
            "Vault inicializado | vault_path=%s | pasta_videos=%s",
            self.vault_path.resolve(),
            self.pasta_videos.resolve(),
        )

    def _escrever_atomico(self, caminho: Path, conteudo: str) -> None:
        """Escreve um ficheiro UTF-8 de forma atómica no mesmo sistema de ficheiros."""
        caminho.parent.mkdir(parents=True, exist_ok=True)
        conteudo_limpo = _sanitizar_til_conteudo(conteudo)
        tmp_path: Optional[Path] = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                dir=caminho.parent,
                prefix=f".{caminho.stem}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(conteudo_limpo)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())

            # No Windows, o Obsidian/indexador/cloud sync pode bloquear brevemente o ficheiro alvo.
            ultimo_erro: Optional[PermissionError] = None
            for tentativa in range(5):
                try:
                    os.replace(tmp_path, caminho)
                    ultimo_erro = None
                    break
                except PermissionError as exc:
                    ultimo_erro = exc
                    if tentativa < 4:
                        time.sleep(0.15 * (tentativa + 1))

            if ultimo_erro is not None:
                try:
                    caminho.write_text(conteudo_limpo, encoding="utf-8")
                except OSError:
                    raise ultimo_erro
        finally:
            if tmp_path and tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

    def _adicionar_link_se_nao_existir(self, conteudo: str, seccao_titulo: str, novo_link: str) -> str:
        """Adiciona um item a uma secção do Markdown se ele ainda não estiver presente."""
        if novo_link in conteudo:
            return conteudo

        if seccao_titulo in conteudo:
            padrao = re.escape(seccao_titulo) + r"\n+"

            def substituicao(_m):
                return f"{seccao_titulo}\n- {novo_link}\n"

            novo_conteudo, count = re.subn(padrao, substituicao, conteudo, count=1)
            if count > 0:
                return novo_conteudo

        return conteudo.rstrip() + f"\n\n{seccao_titulo}\n- {novo_link}\n"

    def _carregar_historico_vault(self) -> Dict[str, Any]:
        """Carrega o histórico associado a este cofre, se existir."""
        from servicos import carregar_historico, resolver_caminho_historico as _resolver_caminho_historico

        caminho_hist = _resolver_caminho_historico(Path(self.vault_path).resolve())
        if not caminho_hist.exists():
            return {}
        return carregar_historico(caminho_hist) or {}

    def _extrair_entidades_base(self, pessoas: List[PessoaMencionada], organizacoes: List[str]):
        """Filtra pessoas válidas e promove organizações detetadas na lista de pessoas."""
        pessoas_validas = [p for p in pessoas if eh_nome_valido_pessoa(p.nome)]
        organizacoes_extra = {p.nome.strip() for p in pessoas if eh_organizacao(p.nome)}
        organizacoes_todas = list(
            {*[o.strip() for o in organizacoes if o and o.strip()], *organizacoes_extra}
        )
        return pessoas_validas, organizacoes_todas

    def _obter_catalogo_calibre(self) -> Optional[Any]:
        """Carrega o catálogo Calibre configurado para o writer, devolvendo None em caso de erro."""
        try:
            from calibre_catalogo import obter_catalogo_calibre, resolver_caminho_catalogo_cache

            bib = self.biblioteca_calibre or config.BIBLIOTECA_CALIBRE_PADRAO
            if bib is None:
                return None
            snapshot = resolver_caminho_catalogo_cache(
                biblioteca_path=bib.caminho,
                nome_biblioteca=bib.nome,
                cache_dir=config.PASTA_CACHE_CALIBRE_PADRAO,
            )
            return obter_catalogo_calibre(
                snapshot_path=snapshot,
                biblioteca_path=bib.caminho,
                biblioteca_url_nome=bib.url_nome,
            )
        except Exception as exc:
            logger.warning("Catálogo Calibre ignorado por erro: %s", exc)
            return None

    def _resolver_enriquecimentos_obras(
        self,
        obras: List[ObraCitada],
        pessoas: List[PessoaMencionada] | None = None,
        dados_video: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        if not obras:
            return None
        try:
            from calibre_enriquecimento import enriquecer_livros_citados

            catalogo = self._obter_catalogo_calibre()
            if catalogo is None:
                return None
            resultados = enriquecer_livros_citados(
                catalogo=catalogo,
                obras_citadas=obras,
                pessoas_mencionadas=pessoas,
            )
            mapa: Dict[str, Any] = {}
            for item in resultados:
                chave = (getattr(item, "titulo_citado", "") or "").strip().casefold()
                if chave and chave not in mapa:
                    mapa[chave] = item
            return mapa or None
        except Exception as exc:
            logger.warning("Enriquecimento Calibre ignorado por erro: %s", exc)
            return None

    def enriquecer_pessoas_existentes_calibre(self) -> Dict[str, int]:
        """Percorre todas as notas em `Pessoas/` e adiciona/atualiza `### 📚 No Calibre`."""
        stats = {"verificadas": 0, "com_correspondencia": 0, "atualizadas": 0}
        if not self.pasta_pessoas.exists():
            return stats

        catalogo = self._obter_catalogo_calibre()
        if catalogo is None:
            return stats

        for caminho in sorted(self.pasta_pessoas.glob("*.md")):
            stats["verificadas"] += 1
            conteudo = caminho.read_text(encoding="utf-8")
            m_titulo = re.search(r"(?m)^#\s+(.+?)\s*$", conteudo)
            nome = m_titulo.group(1).strip() if m_titulo else caminho.stem
            res_autor = catalogo.consultar_autor(nome)
            livros = getattr(res_autor, "livros", None) or []
            if not livros:
                continue
            stats["com_correspondencia"] += 1
            bloco = self.entidades._formatar_bloco_calibre_autor(livros)
            if not bloco:
                continue
            novo_conteudo = self.entidades._atualizar_seccao_bloco(
                conteudo, "### 📚 No Calibre", bloco
            )
            if novo_conteudo != conteudo:
                self._escrever_atomico(caminho, novo_conteudo)
                stats["atualizadas"] += 1

        return stats

    def _persistir_entidades_relacionadas(
        self,
        nota_wikilink: str,
        pessoas_validas: List[PessoaMencionada],
        obras: List[ObraCitada],
        temas: List[str],
        organizacoes_todas: List[str],
        artefactos: List[ArtefactoIA],
        videos_citados: Optional[List[VideoCitado]] = None,
        enriquecimentos_obras: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Cria/atualiza todas as notas atómicas ligadas a um vídeo ou palestra."""
        catalogo_calibre = self._obter_catalogo_calibre() if pessoas_validas else None
        for p in pessoas_validas:
            obras_desta_pessoa = [o.titulo for o in obras if p.nome in o.autores]
            livros_calibre = []
            if catalogo_calibre is not None:
                res_autor = catalogo_calibre.consultar_autor(p.nome)
                livros_calibre = getattr(res_autor, "livros", None) or []
            self.salvar_ou_atualizar_pessoa(
                p,
                nota_wikilink,
                obras_desta_pessoa,
                livros_calibre=livros_calibre,
            )

        mapa_obras = enriquecimentos_obras or {}

        for o in obras:
            chave = (o.titulo or "").strip().casefold()
            self.salvar_ou_atualizar_obra(
                o,
                nota_wikilink,
                enriquecimento=mapa_obras.get(chave),
                catalogo_zotero=self.catalogo_zotero,
            )

        for t in temas:
            self.salvar_ou_atualizar_tema(t, nota_wikilink)

        for org in organizacoes_todas:
            artefactos_da_org = [
                a.nome
                for a in artefactos
                if a.fabricante_ou_autor and a.fabricante_ou_autor.strip().lower() == org.lower()
            ]
            self.salvar_ou_atualizar_organizacao(org, nota_wikilink, artefactos_da_org)

        for a in artefactos:
            self.salvar_ou_atualizar_artefacto(a, nota_wikilink)

        if videos_citados:
            for v in videos_citados:
                canal_raw = (v.canal_ou_orador or "").strip()
                if canal_raw and eh_nome_valido_pessoa(canal_raw):
                    self.salvar_ou_atualizar_pessoa(
                        PessoaMencionada(
                            nome=canal_raw,
                            papel_ou_bio=f"Referenciado no vídeo citado '{v.titulo_ou_assunto}'.",
                        ),
                        nota_wikilink,
                        [],
                    )

    # ------------------------------------------------------------------
    # Delegação: Diário e Resumos em MOC
    # ------------------------------------------------------------------

    def _obter_diario(self):
        diario = getattr(self, "diario", None)
        if diario is None:
            from vault.diario import DiarioWriter

            diario = DiarioWriter(self)
        return diario

    def _inserir_antes_resenha(self, conteudo: str, bloco_novo: str) -> str | None:
        from vault.diario import DiarioWriter

        return DiarioWriter.inserir_antes_resenha(conteudo, bloco_novo)

    def formatar_entrada_diario(
        self,
        dados_video: Dict[str, Any],
        video_wikilink: str,
        data_leitura: str,
    ) -> str:
        from vault.diario import DiarioWriter

        return DiarioWriter.formatar_entrada_diario(dados_video, video_wikilink, data_leitura)

    def _encontrar_padrao_bloco_moc(
        self,
        texto: str,
        video_wikilink: str,
        video_id: Optional[str] = None,
    ) -> Optional[re.Pattern[str]]:
        from vault.diario import DiarioWriter

        return DiarioWriter.encontrar_padrao_bloco_moc(texto, video_wikilink, video_id)

    def atualizar_resumo_no_moc(
        self,
        dados_video: Dict[str, Any],
        video_wikilink: str,
        caminho_moc: Path,
        data_leitura: Optional[str] = None,
        video_id: Optional[str] = None,
    ) -> None:
        self._obter_diario().atualizar_resumo_no_moc(
            dados_video,
            video_wikilink,
            caminho_moc,
            data_leitura=data_leitura,
            video_id=video_id,
        )

    def atualizar_nota_diaria(
        self,
        dados_video: Dict[str, Any],
        video_wikilink: str,
        analise: AnaliseVideo,
        data_leitura: Optional[str] = None,
        caminho_destino: Optional[Path] = None,
        marcador_id: Optional[str] = None,
    ):
        self._obter_diario().atualizar_nota_diaria(
            dados_video,
            video_wikilink,
            analise,
            data_leitura=data_leitura,
            caminho_destino=caminho_destino,
            marcador_id=marcador_id,
        )

    # ------------------------------------------------------------------
    # Delegação: Entidades
    # ------------------------------------------------------------------

    def _ligar_fabricante(self, fabricante: str, artefacto_nome: str, video_link: str):
        self.entidades.ligar_fabricante(fabricante, artefacto_nome, video_link)

    def salvar_ou_atualizar_pessoa(
        self,
        pessoa: PessoaMencionada,
        video_link: str,
        obras: List[str],
        livros_calibre: Optional[List[Any]] = None,
    ):
        self.entidades.salvar_ou_atualizar_pessoa(
            pessoa,
            video_link,
            obras,
            livros_calibre=livros_calibre,
        )

    def salvar_ou_atualizar_organizacao(
        self,
        nome: str,
        video_link: str,
        artefactos_relacionados: Optional[List[str]] = None,
    ):
        self.entidades.salvar_ou_atualizar_organizacao(nome, video_link, artefactos_relacionados)

    def salvar_ou_atualizar_obra(
        self,
        obra: ObraCitada,
        video_link: str,
        enriquecimento: Optional[Any] = None,
        catalogo_zotero: Optional[Any] = None,
    ):
        catalogo_efetivo = (
            catalogo_zotero if catalogo_zotero is not None else self.catalogo_zotero
        )
        self.entidades.salvar_ou_atualizar_obra(
            obra,
            video_link,
            enriquecimento=enriquecimento,
            catalogo_zotero=catalogo_efetivo,
        )

    def salvar_ou_atualizar_tema(self, tema: str, video_link: str):
        self.entidades.salvar_ou_atualizar_tema(tema, video_link)

    def salvar_ou_atualizar_artefacto(self, artefacto: ArtefactoIA, video_link: str):
        self.entidades.salvar_ou_atualizar_artefacto(artefacto, video_link)

    # ------------------------------------------------------------------
    # Delegação: Vídeos
    # ------------------------------------------------------------------

    def atualizar_indice_canal(self, nome_canal: Optional[str]) -> Optional[Path]:
        return self.canais.atualizar_canal(nome_canal)

    def atualizar_indices_canais(self) -> List[Path]:
        return self.canais.atualizar_todos_canais()

    def _resolver_video_citado(
        self,
        video: VideoCitado,
        historico: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, Optional[str]]:
        return self.videos.resolver_video_citado(video, historico)

    def _renderizar_seccao_videos_citados(
        self,
        videos_citados: List[VideoCitado],
        historico: Optional[Dict[str, Any]] = None,
    ) -> tuple[str, List[str]]:
        return self.videos.renderizar_seccao_videos_citados(videos_citados, historico)

    def salvar_video(
        self,
        dados_video: Dict[str, Any],
        analise: AnaliseVideo,
        data_leitura: Optional[str] = None,
        enriquecimentos_obras: Optional[Dict[str, Any]] = None,
        pasta_destino: Optional[Path] = None,
        nome_nota: Optional[str] = None,
        prefixo_nota: Optional[str] = None,
        registar_diario: bool = True,
        caminho_destino_resumo: Optional[Path] = None,
        profundidade_citacoes: Optional[int] = None,
    ) -> Path:
        if enriquecimentos_obras is None:
            enriquecimentos_obras = self._resolver_enriquecimentos_obras(
                analise.obras,
                dados_video=dados_video,
            )

        return self.videos.salvar_video(
            dados_video,
            analise,
            data_leitura,
            enriquecimentos_obras=enriquecimentos_obras,
            pasta_destino=pasta_destino,
            nome_nota=nome_nota,
            prefixo_nota=prefixo_nota,
            registar_diario=registar_diario,
            caminho_destino_resumo=caminho_destino_resumo,
            profundidade_citacoes=profundidade_citacoes,
        )

    # ------------------------------------------------------------------
    # Delegação: Conferências
    # ------------------------------------------------------------------

    def obter_pasta_conferencia(self, nome_conferencia: str) -> Path:
        return self.conferencias.obter_pasta_conferencia(nome_conferencia)

    def salvar_palestra_conferencia(
        self,
        dados_video: Dict[str, Any],
        agenda: AgendaScout,
        sessao: SessaoScout,
        analise: PalestraAnalise,
        data_leitura: Optional[str] = None,
        historico: Optional[Dict[str, Any]] = None,
        enriquecimentos_obras: Optional[Dict[str, Any]] = None,
    ) -> Path:
        if enriquecimentos_obras is None:
            enriquecimentos_obras = self._resolver_enriquecimentos_obras(
                getattr(analise, "obras", []) or [],
                getattr(analise, "pessoas", []) or [],
            )
        return self.conferencias.salvar_palestra_conferencia(
            dados_video,
            agenda,
            sessao,
            analise,
            data_leitura,
            historico,
            enriquecimentos_obras=enriquecimentos_obras,
        )

    def salvar_ou_atualizar_moc_conferencia(
        self,
        dados_video: Dict[str, Any],
        agenda: AgendaScout,
        palestras_processadas: List[Dict[str, Any]],
        data_leitura: Optional[str] = None,
    ) -> Path:
        return self.conferencias.salvar_ou_atualizar_moc_conferencia(
            dados_video, agenda, palestras_processadas, data_leitura
        )

    def atualizar_diario_conferencia(
        self,
        dados_video: Dict[str, Any],
        agenda: AgendaScout,
        moc_wikilink: str,
        total_palestras: int,
        data_leitura: Optional[str] = None,
        pasta_conf_nome: Optional[str] = None,
    ):
        self.conferencias.atualizar_diario_conferencia(
            dados_video, agenda, moc_wikilink, total_palestras, data_leitura, pasta_conf_nome
        )
