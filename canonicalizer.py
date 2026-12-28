"""
Canonicalização determinística de entidades extraídas por LLM.

Resolve o problema de grafias inconsistentes (erros de ASR, variantes do LLM)
antes de as entidades chegarem ao vault_writer. Três vias, por ordem:

  1. Normalização (acentos, caixa, pontuação, espaços)
  2. Dicionário de aliases explícito (aliases.yaml)
  3. Fuzzy match contra os canónicos já conhecidos (rapidfuzz)

Cada fusão é registada em decisoes.jsonl. Pares ambíguos (score médio)
vão para revisao.md. O dicionário aprende: cada fusão confirmada é
gravada em aliases.yaml para resolução determinística futura.

Este módulo é agnóstico em relação ao config: todos os parâmetros
(paths, thresholds, flags) entram pelo __init__. Assim é testável
isoladamente e reutilizável fora do pipeline.
"""

from __future__ import annotations

import json
import re
import os
import unicodedata
from dataclasses import dataclass, field
from datetime import date

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml
from rapidfuzz import fuzz, process

import config

from models import ArtefactoIA, ObraCitada, PessoaMencionada
from utils import eh_nome_valido_pessoa

_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_YAML_DUMPER = getattr(yaml, "CSafeDumper", yaml.SafeDumper)


def _yaml_carregar(texto: str) -> Any:
    return yaml.load(texto, Loader=_YAML_LOADER)


def _yaml_gravar(dados: Any) -> str:
    return yaml.dump(dados, Dumper=_YAML_DUMPER, allow_unicode=True, sort_keys=True)

# ---------------------------------------------------------------------------
# Normalização base
# ---------------------------------------------------------------------------

def norm(s: str) -> str:
    """Normaliza uma string para comparação: sem acentos, minúsculas, sem pontuação."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def chave_bloqueio(nome: str) -> str:
    """
    Chave de blocking para reduzir o espaço de comparação fuzzy.
    Usa o último token (sobrenome para pessoas, palavra final para orgs/artefactos).
    """
    tokens = norm(nome).split()
    return tokens[-1] if tokens else ""


# ---------------------------------------------------------------------------
# Estruturas de decisão
# ---------------------------------------------------------------------------

@dataclass
class Decisao:
    tipo: str                  # "pessoa", "artefacto", "obra", "organizacao", "tema"
    raw: str
    canonical: str
    metodo: str                # "exato", "alias", "fuzzy", "fallback"
    score: Optional[int] = None
    incerto: bool = False
    data: str = field(default_factory=lambda: date.today().isoformat())
    observacao: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        dados: Dict[str, Any] = {
            "tipo": self.tipo,
            "raw": self.raw,
            "canonical": self.canonical,
            "metodo": self.metodo,
            "score": self.score,
            "incerto": self.incerto,
            "data": self.data,
        }
        if self.observacao and self.observacao.strip():
            dados["observacao"] = self.observacao.strip()
        return dados


# ---------------------------------------------------------------------------
# Canonicalizer
# ---------------------------------------------------------------------------

class Canonicalizer:
    """
    Resolve nomes para formas canónicas, com dicionário persistente e fuzzy match.

    Uso típico (dentro do analyzer, no fim do Map-Reduce):

        canon = Canonicalizer()
        pessoas = canon.canonicalizar_pessoas(todas_pessoas)
        artefactos = canon.canonicalizar_artefactos(todos_artefactos)
        ...
        canon.gravar()   # persiste aliases.yaml, decisoes.jsonl, revisao.md
    """

    # Tipos suportados — usado para inicializar a estrutura do dicionário.
    TIPOS = ("pessoa", "artefacto", "obra", "organizacao", "tema")

    def __init__(
        self,
        aliases_path: Path = Path("aliases.yaml"),
        decisoes_path: Path = Path("decisoes.jsonl"),
        revisao_path: Path = Path("revisao.md"),
        threshold_fusao_auto: int = 95,
        threshold_revisao: int = 85,
        blocking_por_ultimo_token: bool = True,
        aprender_aliases: bool = True,
        escrever_revisao: bool = True,
        escrever_decisoes: bool = True,
        construir_lookup: bool = True,
    ):
        self.aliases_path = Path(aliases_path)
        self.decisoes_path = Path(decisoes_path)
        self.revisao_path = Path(revisao_path)

        self.threshold_fusao_auto = threshold_fusao_auto
        self.threshold_revisao = threshold_revisao
        self.blocking_por_ultimo_token = blocking_por_ultimo_token
        self.aprender_aliases = aprender_aliases
        self.escrever_revisao = escrever_revisao
        self.escrever_decisoes = escrever_decisoes

        self._decisoes: List[Decisao] = []
        self._revisao: List[Decisao] = []

        # Estrutura em memória: tipo -> {canonical: [aliases...]}
        self._observacoes: Dict[str, Dict[str, str]] = {t: {} for t in self.TIPOS}
        self._dict: Dict[str, Dict[str, List[str]]] = self._carregar_aliases()

        # Índices derivados para lookup rápido: tipo -> {norm(alias): canonical}
        self._lookup: Dict[str, Dict[str, str]] = {}
        if construir_lookup:
            self._reconstruir_lookup()

    # ------------------------------------------------------------------
    # Persistência
    # ------------------------------------------------------------------

    def _carregar_aliases(self) -> Dict[str, Dict[str, List[str]]]:
        base: Dict[str, Dict[str, List[str]]] = {t: {} for t in self.TIPOS}
        self._observacoes = {t: {} for t in self.TIPOS}
        if not self.aliases_path.exists():
            return base
        raw = _yaml_carregar(self.aliases_path.read_text(encoding="utf-8")) or {}
        for tipo, entries in raw.items():
            if not isinstance(entries, dict):
                continue
            for canonical, data in entries.items():
                aliases: List[str] = []
                observacao = ""
                if isinstance(data, dict):
                    aliases = list(data.get("aliases", []) or [])
                    observacao = str(data.get("observacao", "") or "").strip()
                elif isinstance(data, list):
                    aliases = list(data)
                base.setdefault(tipo, {})[canonical] = aliases
                if observacao:
                    self._observacoes.setdefault(tipo, {})[canonical] = observacao
        return base

    def _reconstruir_lookup(self):
        self._lookup = {}
        for tipo, entries in self._dict.items():
            idx: Dict[str, str] = {}
            for canonical, aliases in entries.items():
                idx[norm(canonical)] = canonical
                for a in aliases:
                    idx[norm(a)] = canonical
            self._lookup[tipo] = idx


    def _caminho_backup_decisoes(self, indice: int) -> Path:
        """Gera o caminho do ficheiro rodado, ex.: decisoes.1.jsonl."""
        return self.decisoes_path.with_name(
            f"{self.decisoes_path.stem}.{indice}{self.decisoes_path.suffix}"
        )

    def _rodar_decisoes_se_necessario(self, bytes_novos: int) -> None:
        max_bytes = getattr(config, "DECISOES_MAX_BYTES", 2 * 1024 * 1024)
        max_backups = getattr(config, "DECISOES_MAX_BACKUPS", 3)

        if not self.decisoes_path.exists():
            return

        tamanho_atual = self.decisoes_path.stat().st_size
        if tamanho_atual + bytes_novos <= max_bytes:
            return

        if max_backups <= 0:
            self.decisoes_path.unlink(missing_ok=True)
            return

        mais_antigo = self._caminho_backup_decisoes(max_backups)
        if mais_antigo.exists():
            mais_antigo.unlink()

        for idx in range(max_backups, 1, -1):
            origem = self._caminho_backup_decisoes(idx - 1)
            destino = self._caminho_backup_decisoes(idx)
            if origem.exists():
                os.replace(origem, destino)

        os.replace(self.decisoes_path, self._caminho_backup_decisoes(1))
        
    def _filtrar_decisoes_novas(self, decisoes: List[Any]) -> List[Any]:
        """Devolve apenas decisões inéditas para (tipo, raw) ou com mudança de estado."""
        ultimo_estado: dict[tuple[Any, Any], tuple[Any, Any, Any, Any]] = {}

        if self.decisoes_path.exists():
            for linha in self.decisoes_path.read_text(encoding="utf-8").splitlines():
                linha = linha.strip()
                if not linha:
                    continue
                try:
                    registo = json.loads(linha)
                except json.JSONDecodeError:
                    continue
                chave = (registo.get("tipo"), registo.get("raw"))
                ultimo_estado[chave] = (
                    registo.get("canonical"),
                    registo.get("metodo"),
                    registo.get("incerto"),
                    (registo.get("observacao") or "").strip(),
                )

        filtradas: List[Any] = []
        for d in decisoes:
            chave = (d.tipo, d.raw)
            estado_atual = (d.canonical, d.metodo, d.incerto, (d.observacao or "").strip())
            if ultimo_estado.get(chave) != estado_atual:
                filtradas.append(d)
                ultimo_estado[chave] = estado_atual

        return filtradas

    def gravar(self):
        """Persiste aliases.yaml, decisoes.jsonl e revisao.md (respeitando os flags)."""
        # Garante que os diretórios existem antes de escrever
        for p in {self.aliases_path, self.decisoes_path, self.revisao_path}:
            p.parent.mkdir(parents=True, exist_ok=True)

        # 1. aliases.yaml — reescreve o estado atual do dicionário
        if self.aprender_aliases:
            payload: Dict[str, Dict[str, Any]] = {}
            for tipo, entries in self._dict.items():
                payload_tipo: Dict[str, Any] = {}
                obs_tipo = self._observacoes.get(tipo, {})
                for canonical, aliases in entries.items():
                    obs = (obs_tipo.get(canonical) or "").strip()
                    if obs:
                        payload_tipo[canonical] = {
                            "aliases": list(aliases),
                            "observacao": obs,
                        }
                    else:
                        payload_tipo[canonical] = list(aliases)
                payload[tipo] = payload_tipo
            self.aliases_path.write_text(
                _yaml_gravar(payload),
                encoding="utf-8",
            )

        
        # 2. decisoes.jsonl — append (auditoria) sem duplicados por (tipo, raw) e estado
        if self.escrever_decisoes and self._decisoes:
            decisoes_a_gravar = self._filtrar_decisoes_novas(self._decisoes)
            if decisoes_a_gravar:
                linhas_decisoes = [
                    json.dumps(d.to_dict(), ensure_ascii=False) + "\n"
                    for d in decisoes_a_gravar
                ]
                bytes_novos = sum(len(linha.encode("utf-8")) for linha in linhas_decisoes)
                self._rodar_decisoes_se_necessario(bytes_novos)

                with self.decisoes_path.open("a", encoding="utf-8") as f:
                    f.writelines(linhas_decisoes)

                if self.decisoes_path.stat().st_size > getattr(config, "DECISOES_MAX_BYTES", 2 * 1024 * 1024):
                    bytes_novos = 0
                    self._rodar_decisoes_se_necessario(bytes_novos)
                

       
        # 3. revisao.md — acrescenta apenas pares ambíguos inéditos
        if self.escrever_revisao and self._revisao:
            cabecalho = "# Revisão de canonicalização"
            linhas_existentes: List[str] = []

            if self.revisao_path.exists():
                conteudo_atual = self.revisao_path.read_text(encoding="utf-8")
                linhas_existentes = [
                    linha.strip() for linha in conteudo_atual.splitlines()
                    if linha.strip() and linha.strip() != cabecalho
                ]

            # Conjunto para deduplicar pela assinatura do par (ignora variações de score)
            pares_registados = set()
            for linha in linhas_existentes:
                # Extrai a parte "- **tipo**: `raw` → `canonical`"
                chave = linha.split(" (score ")[0]
                pares_registados.add(chave)

            novas_linhas = []
            for d in self._revisao:
                assinatura = f"- **{d.tipo}**: `{d.raw}` → `{d.canonical}`"
                if assinatura not in pares_registados:
                    pares_registados.add(assinatura)
                    novas_linhas.append(f"{assinatura} (score {d.score}, método {d.metodo})")

            if novas_linhas or not self.revisao_path.exists():
                todas_linhas = [cabecalho, ""] + linhas_existentes + novas_linhas
                self.revisao_path.write_text("\n".join(todas_linhas) + "\n", encoding="utf-8")

    # ------------------------------------------------------------------
    # Núcleo: resolução de um nome
    # ------------------------------------------------------------------

    def _resolver(self, tipo: str, nome: str) -> Tuple[str, Decisao]:
        """
        Resolve `nome` para canónico. Devolve (canonical, decisao).
        Não grava no dicionário — isso é feito pelo chamador via _registar_fusao.
        """
        nome = (nome or "").strip()
        if not nome:
            return "", Decisao(tipo, nome, nome, "fallback")

        n = norm(nome)

        # Via 1: match exato ou por alias no dicionário
        if n in self._lookup.get(tipo, {}):
            canonical = self._lookup[tipo][n]
            metodo = "exato" if norm(canonical) == n else "alias"
            return canonical, Decisao(tipo, nome, canonical, metodo)

        # Via 1.5 (NOVA): match por normalização contra os canónicos existentes.
        # Apanha variantes de pontuação/caixa/acentos que o `norm()` colapsa
        # (ex.: "Fine-Tuning" vs "Fine Tuning", "GPT-4o" vs "GPT 4o").
        for canon_existente in self._dict.get(tipo, {}):
            if norm(canon_existente) == n:
                return canon_existente, Decisao(tipo, nome, canon_existente, "exato")

        # Via 2: fuzzy contra os canónicos conhecidos, com blocking opcional
        candidatos = list(self._dict.get(tipo, {}).keys())
        if candidatos:
            if self.blocking_por_ultimo_token:
                kb = chave_bloqueio(nome)
                restritos = [c for c in candidatos if chave_bloqueio(c) == kb] or candidatos
            else:
                restritos = candidatos

            candidato, score, _ = process.extractOne(
                nome, restritos, scorer=fuzz.token_sort_ratio
            )
            if score >= self.threshold_fusao_auto:
                return candidato, Decisao(tipo, nome, candidato, "fuzzy", int(score))
            if score >= self.threshold_revisao:
                d = Decisao(tipo, nome, candidato, "fuzzy", int(score), incerto=True)
                self._revisao.append(d)
                # Não funde automaticamente — devolve o raw como canónico próprio
                return nome, Decisao(tipo, nome, nome, "fallback")
                    
               

        # Via 3: fallback — nome novo, fica como está
        return nome, Decisao(tipo, nome, nome, "fallback")


    def _registar_fusao(self, tipo: str, canonical: str, raw: str, decisao: Decisao):
        """
        Regista a fusão no dicionário em memória e no lookup.
        Garante que o canónico entra sempre no `_dict` e no `_lookup`,
        mesmo quando `raw == canonical` (caso contrário, a próxima execução
        não o encontraria por normalização).
        """
        # Garante que o canónico existe no dicionário (mesmo com lista de aliases vazia)
        entry = self._dict.setdefault(tipo, {}).setdefault(canonical, [])

        # Lookup do próprio canónico — sempre atualizado
        self._lookup.setdefault(tipo, {})[norm(canonical)] = canonical

        # Alias explícito — só se for diferente após normalização
        if self.aprender_aliases and norm(raw) != norm(canonical):
            existentes_norm = {norm(a) for a in entry} | {norm(canonical)}
            if norm(raw) not in existentes_norm:
                entry.append(raw)
            self._lookup[tipo][norm(raw)] = canonical

        self._decisoes.append(decisao)
        
    # ------------------------------------------------------------------
    # API por tipo — pessoas
    # ------------------------------------------------------------------

    def canonicalizar_pessoas(self, pessoas: List[PessoaMencionada]) -> List[PessoaMencionada]:
        """
        Funde pessoas com a mesma identidade canónica.
        Preserva a bio mais longa (como no desduplicar_pessoas original).
        """
        grupos: Dict[str, PessoaMencionada] = {}
        for p in pessoas:
            if not p.nome or not eh_nome_valido_pessoa(p.nome):
                continue
            canonical, decisao = self._resolver("pessoa", p.nome)
            if not canonical:
                continue
            self._registar_fusao("pessoa", canonical, p.nome, decisao)

            if canonical not in grupos:
                grupos[canonical] = PessoaMencionada(
                    nome=canonical, papel_ou_bio=p.papel_ou_bio or ""
                )
            else:
                atual = grupos[canonical]
                if len(p.papel_ou_bio or "") > len(atual.papel_ou_bio or ""):
                    atual.papel_ou_bio = p.papel_ou_bio
        return list(grupos.values())


    # ------------------------------------------------------------------
    # API por tipo — artefactos
    # ------------------------------------------------------------------

    def canonicalizar_artefactos(self, artefactos: List[ArtefactoIA]) -> List[ArtefactoIA]:
        """
        Funde artefactos com o mesmo nome canónico.
        Preserva o subtipo mais específico (não-modelo ganha a modelo),
        o fabricante preenchido e a descrição mais longa.
        """
        grupos: Dict[str, ArtefactoIA] = {}
        for a in artefactos:
            if not a.nome or not a.nome.strip():
                continue
            canonical, decisao = self._resolver("artefacto", a.nome)
            if not canonical:
                continue
            self._registar_fusao("artefacto", canonical, a.nome, decisao)

            if canonical not in grupos:
                grupos[canonical] = ArtefactoIA(
                    nome=canonical,
                    subtipo=a.subtipo,
                    fabricante_ou_autor=a.fabricante_ou_autor,
                    descricao=a.descricao,
                )
            else:
                atual = grupos[canonical]
                if atual.subtipo == "modelo" and a.subtipo != "modelo":
                    atual.subtipo = a.subtipo
                if not atual.fabricante_ou_autor and a.fabricante_ou_autor:
                    atual.fabricante_ou_autor = a.fabricante_ou_autor
                if not atual.descricao and a.descricao:
                    atual.descricao = a.descricao
                elif a.descricao and len(a.descricao) > len(atual.descricao or ""):
                    atual.descricao = a.descricao
        return list(grupos.values())

    # ------------------------------------------------------------------
    # API por tipo — obras
    # ------------------------------------------------------------------

    def canonicalizar_obras(self, obras: List[ObraCitada]) -> List[ObraCitada]:
        grupos: Dict[str, ObraCitada] = {}
        for o in obras:
            if not o.titulo or not o.titulo.strip():
                continue
            canonical, decisao = self._resolver("obra", o.titulo)
            if not canonical:
                continue
            self._registar_fusao("obra", canonical, o.titulo, decisao)

            autores_final: List[str] = []
            vistos: set[str] = set()
            for autor in (o.autores or []):
                autor_limpo = (autor or "").strip()
                if not autor_limpo or not eh_nome_valido_pessoa(autor_limpo):
                    continue
                autor_canon, dec_autor = self._resolver("pessoa", autor_limpo)
                if autor_canon:
                    self._registar_fusao("pessoa", autor_canon, autor_limpo, dec_autor)
                    chave_autor = norm(autor_canon)
                    if chave_autor not in vistos:
                        vistos.add(chave_autor)
                        autores_final.append(autor_canon)

            if canonical not in grupos:
                grupos[canonical] = ObraCitada(
                    titulo=canonical,
                    tipo=o.tipo,
                    autores=autores_final,
                    contexto=o.contexto,
                )
            else:
                atual = grupos[canonical]
                vistos_atual = {norm(a) for a in (atual.autores or [])}
                autores_fundidos = list(atual.autores or [])
                for a in autores_final:
                    if norm(a) not in vistos_atual:
                        vistos_atual.add(norm(a))
                        autores_fundidos.append(a)
                atual.autores = autores_fundidos
                if not atual.contexto and o.contexto:
                    atual.contexto = o.contexto
        return list(grupos.values())
    # ------------------------------------------------------------------
    # API por tipo — organizações e temas (strings simples)
    # ------------------------------------------------------------------

    def canonicalizar_strings(self, tipo: str, itens: List[str]) -> List[str]:
        """
        Para organizações e temas. `tipo` deve ser "organizacao" ou "tema".
        Devolve strings canónicas, sem duplicados, preservando ordem de primeira aparição.
        """
        if tipo not in ("organizacao", "tema"):
            raise ValueError(f"canonicalizar_strings: tipo inválido '{tipo}' (use 'organizacao' ou 'tema')")

        vistos: Dict[str, str] = {}   # canonical_norm -> canonical
        resultado: List[str] = []
        for item in itens:
            if not item or not item.strip():
                continue
            canonical, decisao = self._resolver(tipo, item)
            if not canonical:
                continue
            self._registar_fusao(tipo, canonical, item, decisao)
            chave = norm(canonical)
            if chave not in vistos:
                vistos[chave] = canonical
                resultado.append(canonical)
        return resultado


# ---------------------------------------------------------------------------
# Revisão interativa de pares ambíguos (revisao.md -> aliases.yaml)
# ---------------------------------------------------------------------------

_PADRAO_LINHA_REVISAO = re.compile(
    r"^-\s+\*\*(?P<tipo>[^*]+)\*\*:\s+`(?P<raw>[^`]+)`\s*→\s*`(?P<canonical>[^`]+)`"
    r"(?:\s*\(score\s+(?P<score>\d+),\s*método\s+(?P<metodo>[^)]+)\))?\s*$"
)


@dataclass(frozen=True)
class ItemRevisao:
    """Representa um par ambíguo pendente em `revisao.md`."""

    tipo: str
    raw: str
    canonical: str
    score: Optional[int] = None
    metodo: str = "fuzzy"
    linha_original: str = ""

    @property
    def assinatura(self) -> str:
        return f"- **{self.tipo}**: `{self.raw}` → `{self.canonical}`"


def ler_itens_revisao(revisao_path: str | Path) -> List[ItemRevisao]:
    """Lê os pares ambíguos pendentes em `revisao.md`."""
    caminho = Path(revisao_path)
    if not caminho.exists():
        return []

    itens: List[ItemRevisao] = []
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha_limpa = linha.strip()
        match = _PADRAO_LINHA_REVISAO.match(linha_limpa)
        if not match:
            continue
        score_str = match.group("score")
        itens.append(
            ItemRevisao(
                tipo=match.group("tipo").strip(),
                raw=match.group("raw").strip(),
                canonical=match.group("canonical").strip(),
                score=int(score_str) if score_str is not None else None,
                metodo=(match.group("metodo") or "fuzzy").strip(),
                linha_original=linha_limpa,
            )
        )
    return itens


def remover_item_revisao(
    revisao_path: str | Path,
    item: ItemRevisao,
    substituicoes_canonico: Optional[Dict[str, str]] = None,
) -> bool:
    """Remove o par indicado de `revisao.md`, preservando (e atualizando, se pedido) as restantes entradas."""
    caminho = Path(revisao_path)
    if not caminho.exists():
        return False

    cabecalho = "# Revisão de canonicalização"
    linhas_originais = caminho.read_text(encoding="utf-8").splitlines()
    restantes: List[str] = []
    assinaturas_vistas: set[str] = set()
    removido = False

    substituicoes_norm: Dict[str, str] = {}
    if substituicoes_canonico:
        for antigo, novo in substituicoes_canonico.items():
            if antigo and novo and norm(antigo) != norm(novo):
                substituicoes_norm[norm(antigo)] = novo.strip()

    for linha in linhas_originais:
        linha_limpa = linha.strip()
        if not linha_limpa or linha_limpa == cabecalho:
            continue
        chave_linha = linha_limpa.split(" (score ")[0].strip()
        if chave_linha == item.assinatura:
            removido = True
            continue

        linha_final = linha_limpa
        if substituicoes_norm:
            match = _PADRAO_LINHA_REVISAO.match(linha_limpa)
            if match and match.group("tipo").strip() == item.tipo:
                raw_linha = match.group("raw").strip()
                canon_linha = match.group("canonical").strip()
                novo_canon = substituicoes_norm.get(norm(canon_linha))
                if novo_canon:
                    if norm(raw_linha) == norm(novo_canon):
                        continue
                    sufixo = ""
                    if match.group("score") is not None:
                        metodo_linha = (match.group("metodo") or "fuzzy").strip()
                        sufixo = f" (score {match.group('score')}, método {metodo_linha})"
                    linha_final = f"- **{item.tipo}**: `{raw_linha}` → `{novo_canon}`{sufixo}"

        chave_final = linha_final.split(" (score ")[0].strip()
        if chave_final not in assinaturas_vistas:
            assinaturas_vistas.add(chave_final)
            restantes.append(linha_final)

    if not removido:
        return False

    if restantes:
        caminho.write_text("\n".join([cabecalho, ""] + restantes) + "\n", encoding="utf-8")
    else:
        caminho.write_text("", encoding="utf-8")
    return True


def _combinar_observacoes(existente: str, nova: str) -> str:
    """Combina duas observações preservando o histórico sem duplicar linhas idênticas."""
    partes: List[str] = []
    vistas: set[str] = set()
    for bloco in (existente, nova):
        for linha in (bloco or "").splitlines():
            limpa = linha.strip()
            if limpa and limpa.casefold() not in vistas:
                vistas.add(limpa.casefold())
                partes.append(limpa)
    return "\n".join(partes)


def _fundir_entrada_no_dicionario(
    entradas_tipo: Dict[str, List[str]],
    origem: str,
    destino: str,
    observacoes_tipo: Optional[Dict[str, str]] = None,
) -> None:
    """Funde `origem` (e eventuais aliases/observações seus) em `destino`, removendo chave duplicada de `origem`."""
    origem_limpa = (origem or "").strip()
    destino_limpo = (destino or "").strip()
    if not destino_limpo:
        return

    candidatos_alias: List[str] = []
    obs_migradas: List[str] = []
    if origem_limpa:
        chaves_a_remover = [
            k
            for k in list(entradas_tipo.keys())
            if k != destino_limpo and (k == origem_limpa or norm(k) == norm(origem_limpa))
        ]
        for chave in chaves_a_remover:
            aliases_antigos = entradas_tipo.pop(chave, [])
            candidatos_alias.append(chave)
            candidatos_alias.extend(aliases_antigos)
            if observacoes_tipo is not None:
                obs_antiga = observacoes_tipo.pop(chave, "").strip()
                if obs_antiga:
                    obs_migradas.append(obs_antiga)
        candidatos_alias.append(origem_limpa)

    aliases_destino = entradas_tipo.setdefault(destino_limpo, [])
    vistos_norm = {norm(destino_limpo)} | {norm(a) for a in aliases_destino}
    for cand in candidatos_alias:
        cand_limpo = (cand or "").strip()
        if cand_limpo and norm(cand_limpo) not in vistos_norm:
            aliases_destino.append(cand_limpo)
            vistos_norm.add(norm(cand_limpo))

    if observacoes_tipo is not None and obs_migradas:
        obs_atual = observacoes_tipo.get(destino_limpo, "")
        for obs in obs_migradas:
            obs_atual = _combinar_observacoes(obs_atual, obs)
        if obs_atual:
            observacoes_tipo[destino_limpo] = obs_atual


def resolver_item_revisao(
    aliases_path: str | Path,
    decisoes_path: str | Path,
    revisao_path: str | Path,
    item: ItemRevisao,
    acao: str,
    canonico_personalizado: Optional[str] = None,
    observacao: Optional[str] = None,
) -> bool:
    """
    Resolve um par de `revisao.md`:
      - `acao='aprovar'`: funde `raw → canonical` (mantém `canonical`).
      - `acao='inverter'`: funde `canonical → raw` (promove `raw` a canónico).
      - `acao='personalizar'`: funde ambos em `canonico_personalizado`.
      - `acao='rejeitar'`: mantém separado como entidade distinta.
    Se `observacao` for fornecida, guarda a nota no canónico em `aliases.yaml` e no registo em `decisoes.jsonl`.
    """
    if acao not in ("aprovar", "inverter", "personalizar", "rejeitar"):
        raise ValueError(
            f"Ação inválida para revisão: {acao!r} "
            "(use 'aprovar', 'inverter', 'personalizar' ou 'rejeitar')"
        )

    canon = Canonicalizer(
        aliases_path=Path(aliases_path),
        decisoes_path=Path(decisoes_path),
        revisao_path=Path(revisao_path),
        aprender_aliases=True,
        escrever_revisao=False,
        escrever_decisoes=True,
        construir_lookup=False,
    )

    entradas_tipo = canon._dict.setdefault(item.tipo, {})
    observacoes_tipo = canon._observacoes.setdefault(item.tipo, {})
    obs_limpa = (observacao or "").strip() or None
    substituicoes_canonico: Optional[Dict[str, str]] = None

    if acao == "aprovar":
        _fundir_entrada_no_dicionario(
            entradas_tipo,
            origem=item.raw,
            destino=item.canonical,
            observacoes_tipo=observacoes_tipo,
        )
        if obs_limpa:
            observacoes_tipo[item.canonical] = _combinar_observacoes(
                observacoes_tipo.get(item.canonical, ""), obs_limpa
            )
        canon._decisoes.append(
            Decisao(
                tipo=item.tipo,
                raw=item.raw,
                canonical=item.canonical,
                metodo="revisao_manual",
                score=item.score,
                incerto=False,
                observacao=obs_limpa,
            )
        )
        substituicoes_canonico = {item.raw: item.canonical}
    elif acao == "inverter":
        _fundir_entrada_no_dicionario(
            entradas_tipo,
            origem=item.canonical,
            destino=item.raw,
            observacoes_tipo=observacoes_tipo,
        )
        if obs_limpa:
            observacoes_tipo[item.raw] = _combinar_observacoes(
                observacoes_tipo.get(item.raw, ""), obs_limpa
            )
        canon._decisoes.append(
            Decisao(
                tipo=item.tipo,
                raw=item.canonical,
                canonical=item.raw,
                metodo="revisao_manual_invertida",
                score=item.score,
                incerto=False,
                observacao=obs_limpa,
            )
        )
        substituicoes_canonico = {item.canonical: item.raw}
    elif acao == "personalizar":
        destino = (canonico_personalizado or "").strip()
        if not destino:
            raise ValueError("`canonico_personalizado` é obrigatório quando `acao='personalizar'`.")
        _fundir_entrada_no_dicionario(
            entradas_tipo,
            origem=item.raw,
            destino=destino,
            observacoes_tipo=observacoes_tipo,
        )
        _fundir_entrada_no_dicionario(
            entradas_tipo,
            origem=item.canonical,
            destino=destino,
            observacoes_tipo=observacoes_tipo,
        )
        if obs_limpa:
            observacoes_tipo[destino] = _combinar_observacoes(
                observacoes_tipo.get(destino, ""), obs_limpa
            )
        for origem in (item.raw, item.canonical):
            if norm(origem) != norm(destino):
                canon._decisoes.append(
                    Decisao(
                        tipo=item.tipo,
                        raw=origem,
                        canonical=destino,
                        metodo="revisao_manual_personalizada",
                        score=item.score,
                        incerto=False,
                        observacao=obs_limpa,
                    )
                )
        if not canon._decisoes:
            canon._decisoes.append(
                Decisao(
                    tipo=item.tipo,
                    raw=item.raw,
                    canonical=destino,
                    metodo="revisao_manual_personalizada",
                    score=item.score,
                    incerto=False,
                    observacao=obs_limpa,
                )
            )
        substituicoes_canonico = {item.raw: destino, item.canonical: destino}
    else:
        entradas_tipo.setdefault(item.raw, [])
        if obs_limpa:
            observacoes_tipo[item.raw] = _combinar_observacoes(
                observacoes_tipo.get(item.raw, ""), obs_limpa
            )
        canon._decisoes.append(
            Decisao(
                tipo=item.tipo,
                raw=item.raw,
                canonical=item.raw,
                metodo="revisao_rejeitada",
                score=item.score,
                incerto=False,
                observacao=obs_limpa,
            )
        )

    canon.gravar()
    return remover_item_revisao(
        revisao_path,
        item,
        substituicoes_canonico=substituicoes_canonico,
    )


def separar_e_corrigir_item_revisao(
    aliases_path: str | Path,
    decisoes_path: str | Path,
    revisao_path: str | Path,
    item: ItemRevisao,
    novo_canonico_raw: str,
    novo_canonico_existente: str,
    observacao_raw: Optional[str] = None,
    observacao_existente: Optional[str] = None,
) -> bool:
    """
    Separa um par de `revisao.md` em duas entidades distintas, permitindo corrigir
    a designação canónica (e registar observação) de cada uma delas individualmente.
    Os nomes originais errados (se alterados) ficam guardados como aliases dos novos canónicos.
    """
    dest_raw = (novo_canonico_raw or "").strip()
    dest_exist = (novo_canonico_existente or "").strip()
    if not dest_raw or not dest_exist:
        raise ValueError("Ambas as designações canónicas devem ser preenchidas.")
    if norm(dest_raw) == norm(dest_exist):
        raise ValueError(
            "As duas designações corrigidas são equivalentes; use 'Personalizar' para fundi-las num único canónico."
        )

    canon = Canonicalizer(
        aliases_path=Path(aliases_path),
        decisoes_path=Path(decisoes_path),
        revisao_path=Path(revisao_path),
        aprender_aliases=True,
        escrever_revisao=False,
        escrever_decisoes=True,
        construir_lookup=False,
    )

    entradas_tipo = canon._dict.setdefault(item.tipo, {})
    observacoes_tipo = canon._observacoes.setdefault(item.tipo, {})
    obs_raw_limpa = (observacao_raw or "").strip() or None
    obs_exist_limpa = (observacao_existente or "").strip() or None

    # 1. Corrige/garante o 1.º termo (item.raw -> dest_raw)
    if dest_raw != item.raw:
        _fundir_entrada_no_dicionario(
            entradas_tipo,
            origem=item.raw,
            destino=dest_raw,
            observacoes_tipo=observacoes_tipo,
        )
    else:
        entradas_tipo.setdefault(dest_raw, [])
    if obs_raw_limpa:
        observacoes_tipo[dest_raw] = _combinar_observacoes(
            observacoes_tipo.get(dest_raw, ""), obs_raw_limpa
        )
    canon._decisoes.append(
        Decisao(
            tipo=item.tipo,
            raw=item.raw,
            canonical=dest_raw,
            metodo="revisao_separar_corrigir",
            score=item.score,
            incerto=False,
            observacao=obs_raw_limpa,
        )
    )

    # 2. Corrige/garante o 2.º termo (item.canonical -> dest_exist)
    if dest_exist != item.canonical:
        _fundir_entrada_no_dicionario(
            entradas_tipo,
            origem=item.canonical,
            destino=dest_exist,
            observacoes_tipo=observacoes_tipo,
        )
    else:
        entradas_tipo.setdefault(dest_exist, [])
    if obs_exist_limpa:
        observacoes_tipo[dest_exist] = _combinar_observacoes(
            observacoes_tipo.get(dest_exist, ""), obs_exist_limpa
        )
    canon._decisoes.append(
        Decisao(
            tipo=item.tipo,
            raw=item.canonical,
            canonical=dest_exist,
            metodo="revisao_separar_corrigir",
            score=item.score,
            incerto=False,
            observacao=obs_exist_limpa,
        )
    )

    substituicoes: Dict[str, str] = {}
    if dest_raw != item.raw:
        substituicoes[item.raw] = dest_raw
    if dest_exist != item.canonical:
        substituicoes[item.canonical] = dest_exist

    canon.gravar()
    return remover_item_revisao(
        revisao_path,
        item,
        substituicoes_canonico=substituicoes or None,
    )


@dataclass(frozen=True)
class EntradaCanonica:
    """Representa uma entrada canónica de `aliases.yaml` com aliases e observação."""

    tipo: str
    canonical: str
    aliases: Tuple[str, ...] = ()
    observacao: str = ""


def ler_entradas_canonicas(aliases_path: str | Path) -> List[EntradaCanonica]:
    """Lê todas as entradas canónicas (com aliases e observações) de `aliases.yaml`."""
    caminho = Path(aliases_path)
    if not caminho.exists():
        return []

    canon = Canonicalizer(
        aliases_path=caminho,
        aprender_aliases=False,
        escrever_revisao=False,
        escrever_decisoes=False,
        construir_lookup=False,
    )
    entradas: List[EntradaCanonica] = []
    for tipo, mapa in canon._dict.items():
        obs_tipo = canon._observacoes.get(tipo, {})
        for canonical in sorted(mapa.keys(), key=str.casefold):
            entradas.append(
                EntradaCanonica(
                    tipo=tipo,
                    canonical=canonical,
                    aliases=tuple(mapa[canonical]),
                    observacao=obs_tipo.get(canonical, ""),
                )
            )
    return entradas


def atualizar_observacao_canonico(
    aliases_path: str | Path,
    decisoes_path: str | Path,
    tipo: str,
    canonical: str,
    observacao: str,
) -> bool:
    """Atualiza (ou remove, se vazia) a observação de uma entrada canónica em `aliases.yaml`."""
    canon = Canonicalizer(
        aliases_path=Path(aliases_path),
        decisoes_path=Path(decisoes_path),
        aprender_aliases=True,
        escrever_revisao=False,
        escrever_decisoes=True,
        construir_lookup=False,
    )
    entradas_tipo = canon._dict.get(tipo, {})
    if canonical not in entradas_tipo:
        return False

    obs_limpa = (observacao or "").strip()
    obs_tipo = canon._observacoes.setdefault(tipo, {})
    if obs_limpa:
        obs_tipo[canonical] = obs_limpa
    else:
        obs_tipo.pop(canonical, None)

    canon._decisoes.append(
        Decisao(
            tipo=tipo,
            raw=canonical,
            canonical=canonical,
            metodo="observacao_manual",
            incerto=False,
            observacao=obs_limpa or None,
        )
    )
    canon.gravar()
    return True


def ler_historico_observacoes(decisoes_path: str | Path) -> List[Dict[str, Any]]:
    """Lê de `decisoes.jsonl` o histórico de decisões que contêm observação (mais recentes primeiro)."""
    caminho = Path(decisoes_path)
    if not caminho.exists():
        return []

    registos: List[Dict[str, Any]] = []
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha:
            continue
        try:
            registo = json.loads(linha)
        except json.JSONDecodeError:
            continue
        obs = (registo.get("observacao") or "").strip()
        if obs:
            registos.append(registo)
    registos.reverse()
    return registos
