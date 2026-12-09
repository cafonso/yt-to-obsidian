# 🧠 YouTube to Obsidian Knowledge Graph

Ferramenta automatizada de PKM (*Personal Knowledge Management*) para transformar vídeos e conferências do YouTube num grafo de conhecimento atómico, denso e bidirecional no Obsidian, potenciado pelo Google Gemini.

## 🌟 O que a Ferramenta Extrai Sistematicamente

Para cada vídeo ou palestra processada, é criada uma página estruturada em `Videos/` com:

- **📝 Resumo Executivo:** Síntese densa e clara em português (PT-PT).
- **💡 Principais Takeaways:** Os 3 a 7 ensinamentos mais valiosos.
- **📊 Métricas & Números Chave:** Percentagens, ganhos de eficiência, dados financeiros, benchmarks e custos de *compute*.
- **⚠️ Tensões, Riscos & Mitos Desmontados:** Contraditório, limites técnicos dos modelos e mitos desmistificados.
- **📅 Agenda & Previsões Futuras:** Datas de lançamento anunciadas, conferências, janelas de IPOs ou cronogramas.
- **👤 Pessoas Mencionadas:** Apenas figuras com Nome Completo deduzido, criando notas biográficas dedicadas.
- **📚 Livros, Artigos & Papers:** Título oficial na língua original conectado diretamente com `[[link]]` ao(s) respetivo(s) autor(es) e enriquecimento opcional com os catálogos locais do Calibre (`### 📚 Calibre`) e do Zotero (`## Zotero`).
- **🎬 Vídeos Citados / Referenciados:** Vídeos mencionados no conteúdo ou descrição, cruzados com o histórico do cofre para gerar `[[wikilinks]]` quando já processados.
- **🏢 Organizações & Entidades:** Laboratórios, empresas e instituições chave.
- **🔗 Links & Recursos Mencionados:** URLs de *papers* (arXiv), repositórios GitHub, blogs e ferramentas citadas (com validação opcional de disponibilidade).
- **⏱️ Capítulos / Timestamps:** Linha temporal navegável.
- **🏷️ Temas Abordados:** Terminologia técnica internacional (com tradução opcional entre parênteses).
- **🧩 Artefactos:** Modelos, *frameworks*, ferramentas, agentes, técnicas, *hardware*, plataformas e *datasets* (com fabricante/autor associado), filtrando artefactos já listados como obras citadas.

## 📦 Instalação & Gestão de Dependências

O projeto utiliza `pyproject.toml` (padrão PEP 621) gerido nativamente pelo `uv`. Na raiz do projeto, podes usar os seguintes comandos:

### Sincronizar o ambiente virtual e instalar dependências principais e de desenvolvimento

```
bash
uv sync
```
### Instalar também a interface web (Streamlit) ou transcrição local com Whisper
```Bash
uv sync --extra ui
uv sync --extra audio
```
## ⚙️ Configuração Inicial

> Não existe (ainda) script de setup automático. A configuração faz-se por um ficheiro `.env` na raiz do projeto, ao lado do `config.py` — é lido automaticamente no import, com `override=False` (variáveis reais do ambiente ganham sobre o `.env`). O `.env` está no `.gitignore`; quem clonar tem de o criar.

### Pré-requisitos

- **Python 3.12** — fixado em `.python-version`; o `uv` respeita-o automaticamente.
- **`uv`** — [instalação](https://docs.astral.sh/uv/getting-started/installation/).
- **`ffmpeg`** no `PATH` — necessário para o fallback de áudio e para o fatiamento Map-Reduce de vídeos longos.
- **Chave da API Gemini** — [Google AI Studio](https://aistudio.google.com/apikey).

Verificação rápida:
```powershell
uv --version
ffmpeg -version
```

### Ficheiro `.env` mínimo

Só duas variáveis são realmente obrigatórias:

```dotenv
# Chave da API Gemini (uma destas duas; o código prefere GOOGLE_API_KEY)
GOOGLE_API_KEY=...

# Pasta do cofre Obsidian. Tem de EXISTIR antes do primeiro run.
# As subpastas (Videos/, Pessoas/, Livros/, Temas/, Artefactos/, Organizações/,
# .canonicalizacao/, logs/) são criadas automaticamente.
OBSIDIAN_VAULT_PATH=D:\Obsidian Files
```

Sem `OBSIDIAN_VAULT_PATH`, é usado o fallback genérico `"Obsidian Vault"` (pasta relativa ao cwd). Se essa pasta não existir, o programa termina com:
```
ERRO: nenhum cofre válido. Indicado: None; default: 'Obsidian Vault'.
```

### Ficheiro `.env` completo (todas as opções)

```dotenv
# --- Chave da API (obrigatório) ---
GOOGLE_API_KEY=...
# GEMINI_API_KEY=...           # alternativa; GOOGLE_API_KEY tem prioridade

# --- Cofre Obsidian (obrigatório) ---
OBSIDIAN_VAULT_PATH=D:\Obsidian Files

# --- Calibre (opcional; desativado se ausente) ---
# Sem CALIBRE_LIBRARY_PATH, o Calibre fica desativado (não há fallback).
CALIBRE_LIBRARY_PATH=D:\Biblioteca de Calibre
# Nome da biblioteca no Calibre (para gerar links calibre://). Opcional.
CALIBRE_LIBRARY_URL_NAME=
# Pasta de cache do catálogo. Default: .cache
# CALIBRE_CACHE_DIR=.cache

# --- Zotero (opcional; desativado se ausente) ---
# Sem ZOTERO_DATA_DIR, o Zotero fica desativado.
ZOTERO_DATA_DIR=D:\discoj\documentos\Zotero
# Default: 1. Aceita: 0/1/false/true/nao/não
# ZOTERO_ATIVADO=1

# --- Modelos Gemini (opcional; têm defaults) ---
# GEMINI_MODEL=gemini-3.6-flash
# FALLBACK_MODEL=gemini-3.5-flash-lite
# MODELO_SCOUT=gemini-2.5-flash-lite

# --- Cache local de respostas LLM (opcional) ---
# CACHE_ATIVO=1
# CACHE_DIR_NAME=.cache_llm
# CACHE_VERSAO=v1

# --- Canonicalização de entidades (opcional) ---
# Por omissão, os ficheiros ficam em <vault>/.canonicalizacao/
# CANON_THRESHOLD_FUSAO_AUTO=95
# CANON_THRESHOLD_REVISAO=85

# --- Vídeos longos / Map-Reduce (opcional) ---
# LIMIAR_VIDEO_LONGO=2700       # segundos (45 min)
# DURACAO_CHUNK=1800            # segundos (30 min)

# --- Retry/backoff nas chamadas ao Gemini (opcional) ---
# GEMINI_MAX_TENTATIVAS=5
# GEMINI_BACKOFF_BASE=5.0
# GEMINI_BACKOFF_TETO=120.0
```

### Verificar a configuração

```powershell
uv run python -c "import config; print('Cofre:', config.COFRE_PADRAO); print('Calibre:', config.BIBLIOTECA_CALIBRE_PADRAO); print('Zotero:', config.ZOTERO_DATA_DIR)"
```

Esperado com tudo configurado:
```
Cofre: D:\Obsidian Files
Calibre: BibliotecaCalibreConfig(nome='Principal', caminho=WindowsPath('D:/Biblioteca de Calibre'), url_nome='')
Zotero: D:\discoj\documentos\Zotero
```

Se Calibre ou Zotero não estiverem configurados, aparecem como `None` — e isso é normal: ficam desativados, mas a aplicação funciona.

No arranque do `main.py`, a linha de log confirma que o cofre foi reconhecido:
```
Vault inicializado | vault_path=... | pasta_videos=...
```

E `uv run main.py --help` mostra os flags disponíveis (`--vault`, `--calibre`, `--validar-links`/`--no-validar-links`, `--forcar`, `--split`, `--unico`, `--sem-cache`, `--so-cache`, `--limpar-cache`, `--atualizar-pessoas-calibre`).

### Diagnóstico rápido

| Sintoma | Causa provável |
|---|---|
| `ERRO: cofre do Obsidian não encontrado` | `OBSIDIAN_VAULT_PATH` não definido, ou a pasta não existe |
| `Calibre: None` / `Zotero: None` | Variável correspondente ausente no `.env` (comportamento esperado se não usar) |
| `ffmpeg: command not found` | `ffmpeg` não está no `PATH` |
| `Both GOOGLE_API_KEY and GEMINI_API_KEY are set` | Ambas definidas; o código usa `GOOGLE_API_KEY` |

### O que **não** deve ser versionado

Já no `.gitignore`:
- `.env` — caminhos locais e chaves
- `.cache_llm/`, `.calnotes/`, `metadata.db` — caches e artefactos
- `requirements_lock.txt` — artefacto derivado; o lockfile canónico é o `uv.lock` (versionado)

### Notas

- O `cookies.txt` (opcional, para contornar bloqueios do YouTube) é procurado no **cwd**, não na raiz do projeto. Se o usar, coloque-o na pasta de onde corre o `main.py`.
- O código usa `pathlib.Path`; funciona em Windows, Linux e macOS. Os exemplos acima usam caminhos Windows por ser o ambiente de referência.


### 1. Abrir o Menu Interativo
```
Bash
uv run python main.py
```
### 2. Processar 1 vídeo diretamente
```
Bash
uv run python main.py "https://www.youtube.com/watch?v=..."
```
### 3. Processar vídeos de uma lista (apenas os novos)
```
Bash
uv run python main.py --lista lista_videos.txt
```
### 4. Forçar reprocessamento de vídeos anteriores com as novas regras
```
Bash
uv run python main.py --lista lista_videos.txt --forcar
```
### 5. Forçar modo conferência (dividir em notas por palestra) ou nota única
```
Bash
uv run python main.py "https://www.youtube.com/watch?v=..." --split
uv run python main.py "https://www.youtube.com/watch?v=..." --unico
```
### 6. Usar a interface web
```
Bash
uv run streamlit run app.py
```
### 7. 🧪 Executar Testes Automatizados
A suíte de testes unitários e de integração (com simulação de cofres Obsidian temporários) está em tests/:

```
Bash
uv run pytest
```
## 📅 Integração com o Diário (YYYY-MM-DD.md)
Data de leitura vs. publicação: Regista a entrada na data de visualização (hoje por defeito, ou a data indicada na lista com # YYYY-MM-DD), mantendo no metadado do vídeo a data original de publicação.

Preservação total: Nunca apaga o que escreveste manualmente; injeta o bloco antes de # Resenha do dia (ou no fim do ficheiro).

## 🛡️ Arquitetura Anti-Bloqueio & Vídeos Longos
Fallback de áudio: Se o YouTube bloquear o endpoint de legendas, descarrega o áudio leve (.m4a) via yt-dlp e envia para o Gemini (há também o utilitário som-para-txt.py para transcrição local com faster-whisper).

Pipeline Map-Reduce & The Scout: Vídeos longos são segmentados (ffmpeg para áudio ou fatiamento temporal para texto). Se for conferência com vários oradores, o The Scout mapeia a agenda e gera notas por palestra ligadas a um Índice MOC.

## 📚 Integração com o Calibre e Zotero

- **Calibre:** Ao persistir obras citadas em `Livros/`, o `ObsidianVaultWriter` consulta o catálogo local do Calibre (com cache em `.cache/` por biblioteca, configurável em `config.py` via `CALIBRE_LIBRARY_PATH`, `CALIBRE_LIBRARY_URL_NAME` e `CALIBRE_CACHE_DIR`). Quando encontra correspondência (ou outros livros do mesmo autor), acrescenta/atualiza a secção `### 📚 Calibre` na nota da obra.
- **Zotero:** Tanto na CLI/menu interativo (`main.py`) como na interface web (`app.py`), o catálogo local do Zotero é resolvido via `_resolver_catalogo_zotero()` e passado ao `ObsidianVaultWriter` para cruzar artigos e referências citadas. No `app.py`, o catálogo é mantido em cache (`@_cache_resource`) e o respetivo estado/contagem de itens é apresentado na barra lateral.

## 📁 Estrutura da aplicação


```
├── analyzer.py                   # Comunicação com Gemini, retries/backoff, Map-Reduce e Scout
├── app.py                        # Interface web em Streamlit (processar, revisão, histórico)
├── cache_local.py                # Cache local de respostas LLM
├── calibre_catalogo.py           # Leitura e cache em snapshot do catálogo Calibre por biblioteca
├── calibre_enriquecimento.py     # Cruzamento de obras citadas com o catálogo Calibre
├── canonicalizer.py              # Resolução determinística e fuzzy match de entidades
├── config.py                     # Configurações centralizadas, thresholds e bibliotecas Calibre
├── extrator.py                   # Extração de metadados, legendas e fatiamento via yt-dlp/ffmpeg
├── lote_processamento.py         # Classificação e estatísticas de processamento em lote
├── main.py                       # CLI, menu interativo e orquestração do pipeline
├── models.py                     # Esquemas Pydantic para Structured Outputs
├── README.md                     # Documentação do projeto
├── regras.py                     # Regras puras de decisão (ex.: salto por histórico)
├── scripts/
│   └── listar-modelos.py
├── som-para-txt.py               # Utilitário auxiliar de transcrição local via faster-whisper
├── utils.py                      # Validadores de nomes de pessoas, organizações e utilitários
├── vault_writer.py               # Fachada de compatibilidade para escrita no cofre Obsidian
├── pyproject.toml                # Configuração do projeto, dependências e pytest
├── vault/
│   ├── __init__.py
│   ├── conferencias.py           # Palestras individuais, MOC e diário de conferências
│   ├── core.py                   # Orquestração central, YAML, diários, Calibre e validação de links
│   ├── entidades.py              # Notas de Pessoas, Organizações, Livros/Obras (+ Calibre), Temas e Artefactos
│   └── videos.py                 # Notas de vídeo e resolução de vídeos citados
├── zotero_catalogo.py            # Leitura e cache em snapshot do catálogo Zotero
├── zotero_enriquecimento.py      # Cruzamento de obras/artigos citados com o catálogo Zotero
└── tests/
    ├── __init__.py
    ├── test_app.py
    ├── test_app_ui.py
    ├── test_cache_llm.py
    ├── test_calibre_catalogo_fallback.py
    ├── test_cofre.py
    ├── test_conferencia_casos_limite.py
    ├── test_conferencia_fluxo_feliz.py
    ├── test_conferencia_sem_blocos.py
    ├── test_enriquecimento_livros_citados.py
    ├── test_estatisticas_lote.py
    ├── test_fallback.py
    ├── test_main_casos_limite.py
    ├── test_main_lista_split.py
    ├── test_main_menu_opcao1.py
    ├── test_map_reduce_fluxo_feliz.py
    ├── test_modularizacao_e_consistencia.py
    ├── test_nomes_capítulos_e_diario.py
    ├── test_pkm.py
    ├── test_regras_casos_limite.py
    ├── test_retry_transitorio.py
    ├── test_scout_prompt_regressao.py
    ├── test_validacao_entidades.py
    ├── test_vault_writer.py
    ├── test_videos_citados.py
    ├── test_videos_citados_em_conferencia.py
    └── test_zotero_enriquecimento.py
```
## 🗂️ Cofre Obsidian
Videos/ (e subpastas por conferência com respetivo MOC)

Pessoas/, Organizações/, Livros/, Temas/, Artefactos/

.canonicalizacao/ — estado por cofre, gerado automaticamente:

aliases.yaml — dicionário de aliases (aprendido ao longo do tempo)

decisoes.jsonl — auditoria de cada fusão

revisao.md — pares ambíguos para confirmação manual

YYYY-MM-DD.md (Notas diárias)