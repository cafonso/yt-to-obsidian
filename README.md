# 🧠 YouTube to Obsidian Knowledge Graph

Ferramenta automatizada de PKM (*Personal Knowledge Management*) para transformar vídeos, conferências e coleções (playlists, disciplinas e séries) do YouTube num grafo de conhecimento atómico, denso e bidirecional no Obsidian, potenciado pelo Google Gemini com fallback automático para Groq e DIT.ai quando a quota se esgota.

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

### Sincronizar o ambiente virtual e instalar dependências principais (inclui interface web Streamlit) e de desenvolvimento

```bash
uv sync
```

### Instalar também transcrição local com Whisper (opcional)

```bash
uv sync --extra audio
```

> A interface web (`streamlit`) já faz parte das dependências principais. O fallback Groq (análise) e o Groq Whisper (transcrição) não precisam do extra `audio` — usam a API do Groq.

## ⚙️ Configuração Inicial

> Não existe (ainda) script de setup automático. Cria o ficheiro `.env` na raiz do projeto, ao lado do `config.py` — é lido automaticamente no import, com `override=False` (variáveis reais do ambiente ganham sobre o `.env`). O `.env` está no `.gitignore`; quem clonar tem de o criar.

### Pré-requisitos

- **Python 3.12** — fixado em `.python-version`; o `uv` respeita-o automaticamente.
- **`uv`** — [instalação](https://docs.astral.sh/uv/getting-started/installation/).
- **`ffmpeg`** no `PATH` — necessário para o fallback de áudio e para o fatiamento Map-Reduce de vídeos longos.
- **Chave da API Gemini** — [Google AI Studio](https://aistudio.google.com/apikey).
- **Chave da API Groq** (opcional, mas recomendada) — [console.groq.com](https://console.groq.com/keys). Usada como fallback de análise e para transcrição Whisper quando não há legendas.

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
ERRO: nenhum cofre válido. Indicado: None; por omissão: 'Obsidian Vault'.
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
# Pasta de cache do catálogo. Por omissão: .cache
# CALIBRE_CACHE_DIR=.cache

# --- Zotero (opcional; desativado se ausente) ---
# Sem ZOTERO_DATA_DIR, o Zotero fica desativado.
ZOTERO_DATA_DIR=D:\discoj\documentos\Zotero
# Por omissão: 1. Aceita: 0/1/false/true/nao/não
# ZOTERO_ATIVADO=1

# --- Modelos Gemini (opcional; têm valores por omissão) ---
# GEMINI_MODEL=gemini-3.6-flash
# FALLBACK_MODEL=gemini-3.5-flash-lite
# MODELO_SCOUT=gemini-3.5-flash-lite

# --- Groq (opcional; fallback de quota + Whisper) ---
# GROQ_API_KEY=gsk_...
# GROQ_MODEL=openai/gpt-oss-120b         # ou outro modelo suportado na conta Groq
# Modelos de áudio (Whisper) são detetados automaticamente se disponíveis

# --- DIT.ai (opcional; fallback adicional na cadeia LLM) ---
# DIT_API_KEY=...
# DIT_MODEL=google/gpt-6.2-astra

# --- Cache local de respostas LLM (opcional) ---
# CACHE_ATIVO=1
# CACHE_DIR_NAME=.cache_llm
# CACHE_VERSAO=v1

# --- Canonicalização de entidades (opcional) ---
# Por omissão, os ficheiros ficam em <vault>/.canonicalizacao/
# CANON_THRESHOLD_FUSAO_AUTO=95
# CANON_THRESHOLD_REVISAO=85

# --- Vídeos longos / Map-Reduce (opcional) ---
# LIMIAR_VIDEO_LONGO=2700             # segundos (45 min)
# DURACAO_CHUNK=1800                  # segundos (30 min)
# PAUSA_ENTRE_BLOCOS_SEGUNDOS=15      # pausa entre blocos para evitar 429 (TPM/RPM)

# --- Cadeia reticular de vídeos citados e fios de meada (opcional) ---
# PROFUNDIDADE_CITACOES_PADRAO=2
# PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS=120 # pausa entre vídeos novos no fio (segundos)

# --- Retry/backoff nas chamadas ao Gemini (opcional) ---
# GEMINI_MAX_TENTATIVAS=5
# GEMINI_BACKOFF_BASE=5.0
# GEMINI_BACKOFF_BASE_429=15.0        # base de espera em 429 transitório (RPM/TPM)
# GEMINI_BACKOFF_TETO=120.0
```

## 🔄 Fallback de Quota e Transcrição

Quando a quota do Gemini se esgota, a ferramenta tenta automaticamente:

1. O modelo Gemini lite (se configurado em `FALLBACK_MODEL`).
2. O modelo Groq (se `GROQ_API_KEY` estiver definida).
3. O modelo DIT.ai (se `DIT_API_KEY` estiver definida).

Quando o YouTube não disponibiliza legendas:

1. Descarrega o áudio com `yt-dlp` + `ffmpeg`.
2. Tenta transcrever com **Groq Whisper** (rápido e não consome quota Gemini).
3. Se o Groq Whisper falhar, envia o áudio ao Gemini (comportamento antigo).

Para ver os modelos disponíveis na tua conta Groq:

```powershell
uv run pytest tests/test_modelos_groq.py -v -s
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

E `uv run main.py --help` mostra todos os flags disponíveis (vídeo único, listas, coleções/playlists, sincronização de obras, cache e validação de links).

### Diagnóstico rápido

| Sintoma | Causa provável |
|---|---|
| `ERRO: cofre do Obsidian não encontrado` | `OBSIDIAN_VAULT_PATH` não definido, ou a pasta não existe |
| `Calibre: None` / `Zotero: None` | Variável correspondente ausente no `.env` (comportamento esperado se não usar) |
| `ffmpeg: command not found` | `ffmpeg` não está no `PATH` |
| `Both GOOGLE_API_KEY and GEMINI_API_KEY are set` | Ambas definidas; o código usa `GOOGLE_API_KEY` |

### O que **não** deve ser versionado

Já no `.gitignore`:
- `.env`, `.ssh/` — caminhos locais e chaves
- `.cache/`, `.cache_llm/`, `.calnotes/`, `metadata.db` — caches e artefactos
- `requirements_lock.txt` — artefacto derivado; o lockfile canónico é o `uv.lock` (versionado)

### Notas

- O `cookies.txt` (opcional, para contornar bloqueios do YouTube) é procurado no **cwd**, não na raiz do projeto. Se o usar, coloque-o na pasta de onde corre o `main.py`.
- O código usa `pathlib.Path`; funciona em Windows, Linux e macOS. Os exemplos acima usam caminhos Windows por ser o ambiente de referência.

## 🚀 Guia de Uso no Dia a Dia

### 1. Menu interativo (ponto de entrada rápido)

Se preferires um menu guiado no terminal sem memorizar flags (inclui vídeo único, listas, **coleções/playlists na opção 11**, cadeias/fios nas opções **12–13**, sincronização de obras, cache e troca de bases de dados **Calibre na opção 8** e **Zotero na opção 14**):

```bash
uv run python main.py
```

---

### 2. Processar um vídeo individual

```bash
uv run python main.py "https://www.youtube.com/watch?v=..."
```

O que acontece automaticamente:
1. Extrai metadados e legendas (ou áudio + transcrição Whisper/Gemini se não houver legendas).
2. Analisa o conteúdo e gera uma nota estruturada em `Videos/`.
3. Cria ou atualiza notas ligadas em `Pessoas/`, `Livros/`, `Temas/`, `Artefactos/`, `Organizações/` e a nota-índice do canal em `Videos/Canais/`.
4. Regista o resumo do vídeo na nota diária `YYYY-MM-DD.md` (antes da secção `# Resenha do dia`, se existir).
5. Se o vídeo já tiver sido processado anteriormente (presente no histórico), é saltado automaticamente.

Para reanalisar um vídeo já integrado (por exemplo, após atualizar regras ou prompts):
```bash
uv run python main.py "https://www.youtube.com/watch?v=..." --forcar
```

Se copiares um URL do YouTube que inclui `&list=...` mas quiseres processar **apenas esse vídeo** (sem abrir a playlist):
```bash
uv run python main.py "https://www.youtube.com/watch?v=...&list=..." --no-playlist
```

---

### 3. Processar uma lista de URLs em lote

Cria um ficheiro de texto (ex.: `lista_videos.txt`) com um URL por linha (linhas começadas por `#` são ignoradas):

```bash
uv run python main.py --lista lista_videos.txt
```

- **Retomável:** se a quota da API se esgotar a meio da lista, os vídeos já concluídos ficam registados no histórico; basta voltar a correr o mesmo comando mais tarde para continuar dos restantes.
- **Reprocessar tudo:** junta `--forcar` para ignorar o histórico.

---

### 4. Vídeos longos e conferências (`--split` vs `--unico`)

Por omissão, em vídeos longos (acima de `LIMIAR_VIDEO_LONGO`), o pipeline usa o **Scout** para detetar se é uma conferência com várias palestras ou um vídeo contínuo (Map-Reduce). Podes forçar o comportamento quando necessário:

- **Dividir em notas por palestra + MOC da conferência:**
  ```bash
  uv run python main.py "https://www.youtube.com/watch?v=..." --split
  ```
- **Consolidar tudo numa única nota (mesmo que seja longo):**
  ```bash
  uv run python main.py "https://www.youtube.com/watch?v=..." --unico
  ```

---

### 5. Coleções: Playlists, Disciplinas e Séries

Quando passas um URL de playlist (ou um vídeo com `list=` sem `--no-playlist`), a ferramenta cria uma subpasta dedicada em `Videos/<Coleção>/` com um **MOC** (`<Coleção>.md`) e tabela de progresso.

#### Passo A — Planear primeiro (só criar/atualizar o MOC, sem gastar quota nos vídeos)
```bash
uv run python main.py "https://www.youtube.com/playlist?list=..."
```
Isto extrai a lista de aulas/episódios, gera o MOC com todos os itens marcados como `⏳ pendente` e regista a coleção no diário `YYYY-MM-DD.md`.

#### Passo B — Processar aos poucos (em sessões retomáveis)
Para processar apenas N vídeos de cada vez (ex.: 2 aulas por dia):
```bash
uv run python main.py "https://www.youtube.com/playlist?list=..." --processar-videos --max-videos 2
```
Nas execuções seguintes, basta correr o mesmo comando:
- Itens já processados (`✅`) são saltados automaticamente.
- As notas individuais ficam numeradas dentro da subpasta da coleção (ex.: `Videos/SO2026/Lição 01 - ....md`) e ligadas ao MOC.
- Os resumos detalhados ficam agregados no próprio MOC (secção `## 🗂️ Resumos dos Vídeos`), mantendo o diário `YYYY-MM-DD.md` limpo (apenas com o registo de progresso da coleção).
- Secções manuais `## ...` que adicionares ao MOC ou às notas individuais são preservadas nas atualizações seguintes.

#### Exemplos práticos para Disciplinas e Séries

- **Disciplina / Curso universitário** (pasta própria, prefixo nas notas e últimos 2 vídeos marcados como bónus e saltados):
  ```bash
  uv run python main.py "https://www.youtube.com/playlist?list=..." \
    --tipo-colecao disciplina \
    --nome-colecao "Sistemas Operativos" \
    --codigo-pasta SO2026 \
    --prefixo-item "Lição" \
    --bonus-ultimos 2 \
    --rotulo-bonus "Extra" \
    --saltar-bonus \
    --tags-extra sistemas-operativos cs \
    --processar-videos --max-videos 3
  ```
- **Série temática:**
  ```bash
  uv run python main.py "https://www.youtube.com/playlist?list=..." \
    --tipo-colecao serie \
    --nome-colecao "Designing Data-Intensive Applications" \
    --prefixo-item "Cap." \
    --processar-videos
  ```

Resumo das flags de coleção:
- `--tipo-colecao {playlist,disciplina,serie}` (por omissão: `playlist`)
- `--nome-colecao`, `--codigo-pasta`, `--prefixo-item`, `--tags-extra`
- `--bonus-ultimos N`, `--rotulo-bonus`, `--saltar-bonus`
- `--processar-videos`, `--max-videos N`, `--no-playlist`

---

### 6. Sincronizar obras com Calibre e Zotero

Para reconciliar fichas existentes em `Livros/` com os teus catálogos locais do Calibre e Zotero e criar fichas para aquisições recentes:

```bash
# Simular primeiro sem gravar alterações no cofre
uv run python main.py --sincronizar-obras --dry-run --verbose

# Executar sincronização real
uv run python main.py --sincronizar-obras
```

Opções úteis:
- `--sem-novas`: apenas atualiza/reconcilia fichas que já existem em `Livros/`.
- `--fallback-dias N`: janela de dias a considerar na primeira execução (por omissão: `7`).
- `--calibre` / `-c <nome_ou_caminho>`: seleciona uma biblioteca Calibre específica.
- `--zotero` / `-z <nome_ou_caminho_ou_desativado>`: seleciona uma base de dados Zotero específica (aceita nome conhecido, pasta de dados, caminho direto para `zotero.sqlite`, ou `desativado`).
- `--atualizar-pessoas-calibre`: percorre `Pessoas/` e atualiza a secção `### 📚 No Calibre`.

---

### 7. Cadeia reticular de vídeos citados e fios de meada (mesmo canal)

Em canais que referenciam frequentemente vídeos anteriores (ex.: *Discover AI*), cada nota pode incluir automaticamente a secção **`## 🕸️ Cadeia de Vídeos Citados`** em árvore (`A -> A1, A2`, `B -> B1`) até à profundidade indicada (por omissão: `2`, configurável via `PROFUNDIDADE_CITACOES_PADRAO` ou `--profundidade-citacoes N`).

- **Atualizar a cadeia reticular em notas já existentes no cofre** (sem gastar quota LLM):
  ```bash
  uv run python main.py --atualizar-cadeia-citacoes --profundidade-citacoes 3
  ```
- **Seguir e processar automaticamente vídeos citados do mesmo canal** (retomável; guarda o estado em `<vault>/.fios_meada/`, aplica uma pausa configurável entre vídeos novos para evitar `429` e atualiza as cadeias reticulares no fim):
  ```bash
  uv run python main.py "https://www.youtube.com/watch?v=..." --seguir-fio --profundidade-citacoes 2 --max-videos 5 --pausa-fio 120
  ```
  - `--pausa-fio N` (por omissão `PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS=120`, também ajustável na interface Streamlit): aguarda `N` segundos antes de cada novo vídeo do fio após o primeiro processado na sessão (não espera em vídeos já existentes no histórico nem no fim da execução).
- No menu interativo, estas operações estão disponíveis nas opções **12** (atualizar cadeias) e **13** (seguir fio do mesmo canal).

---

### 8. Cache LLM, observabilidade do pipeline e validação de links (depuração e rapidez)

- `--estado-pipeline`: mostra o resumo do estado persistido por vídeo (passos concluídos, próximo passo, vídeos degradados e último erro) sem necessitar de chamadas a APIs.
- `--estado-pipeline --apenas-problemas`: filtra apenas vídeos incompletos, degradados ou com erro.
- `--sem-cache`: ignora a cache local (`.cache_llm/`) e força novas chamadas ao LLM.
- `--so-cache`: corre apenas a partir da cache local (útil para testar alterações na escrita de notas Markdown sem gastar quota).
- `--limpar-cache`: limpa a cache local do cofre antes de executar.
- `--no-validar-links`: salta a verificação HTTP dos URLs extraídos (útil offline ou para acelerar lotes grandes).

---

### 9. Interface Web (Streamlit)

```bash
uv run streamlit run app.py
```

A interface usa navegação no topo (`st.navigation`) sem barra lateral fixa, organizada em 5 páginas dedicadas (tema claro/escuro em `.streamlit/config.toml`):
1. **Vídeos:** colar um ou vários URLs individuais (com opção de **Seguir fio de vídeos citados do mesmo canal**) e acompanhamento de progresso/logs em `st.status`.
2. **Coleções:** gerar o MOC e processar playlists, disciplinas ou séries de forma incremental, com personalização recolhida por omissão.
3. **Manutenção:** seletor de tarefa para **Sincronizar obras** (Calibre/Zotero, com simulação e tabela de alterações), **Cadeias de citações** e **Revisão interativa de entidades** (aprovar, rejeitar ou editar pares de `revisao.md` diretamente na interface).
4. **Histórico:** alternar entre **Histórico integrado** (consultar, pesquisar e filtrar vídeos e conferências com coluna de estado do pipeline, **pré-visualização** Markdown em **Ver** e abertura direta via `obsidian://open?path=...`) e **Estado do pipeline** (métricas agregadas e tabela filtrável de passos concluídos, próximo passo, vídeos degradados e últimos erros).
5. **Configuração:** definir o caminho do cofre Obsidian (com validação imediata), selecionar a **Biblioteca Calibre** e a **Base de dados Zotero** (bibliotecas conhecidas, caminho personalizado para pasta/`zotero.sqlite` ou `Desativado`), ajustar opções globais de processamento (modo conferência/único, reprocessamento, validação de links, data do diário e profundidade das citações) e verificar o estado das integrações (Zotero, Calibre e modelos LLM).

## 🧪 Testes e Verificação de Tipagem

```powershell
# Suíte completa de testes (unitários, integração e AppTest Streamlit)
.venv\Scripts\python.exe -m pytest

# Verificação estática de tipagem (configurada em pyproject.toml)
ty check
```

> Nota: se a aplicação Streamlit estiver em execução via `uv run streamlit run app.py`, usar diretamente `.venv\Scripts\python.exe -m pytest` evita conflitos de lock na cache do `uv`.

## 🏗️ Arquitetura

> Para diagramas detalhados de camadas, fluxos de execução (vídeos, coleções, fios de meada) e regras internas de canonicalização e escrita segura, consultar [`ARCHITECTURE.md`](ARCHITECTURE.md).

```
.
├── .streamlit/
│   └── config.toml               # Tema dual claro/escuro e espaçamento nativo Streamlit
├── AGENTS.md                     # Convenções e guardrails de desenvolvimento e testes
├── ARCHITECTURE.md               # Documentação detalhada da arquitetura e diagramas Mermaid
├── analyzer.py                   # Orquestração da análise LLM (Map-Reduce, Scout, canonicalização)
├── app.py                        # Ponto de entrada da interface Streamlit (navegação no topo)
├── app_pages/
│   ├── videos.py                 # Página de processamento de vídeos individuais e fios
│   ├── colecoes.py               # Página de playlists, disciplinas e séries
│   ├── manutencao.py             # Página de sincronização de obras, cadeias e revisão interativa
│   ├── historico.py              # Página de histórico integrado, pré-visualização e estado do pipeline
│   └── configuracao.py           # Página de cofre, Calibre/Zotero, opções globais e estado
├── ui_shared.py                  # Estado partilhado, validação de cofre, catálogos e helpers da UI
├── cache_local.py                # Cache de respostas LLM + estado do pipeline (`GestorEstadoPipeline`)
├── calibre_catalogo.py           # Leitura e cache do catálogo Calibre
├── calibre_enriquecimento.py     # Enriquecimento de obras com Calibre
├── calibre_integracao.py         # Integração e resolução de metadados Calibre
├── canonicalizer.py              # Canonicalização de entidades (rapidfuzz) e revisão interativa
├── conferencias_scout.py         # Deteção de conferências e segmentação de palestras (Scout)
├── config.py                     # Configuração via .env (`AppSettings`, Calibre, Zotero)
├── explorar_calibre.py           # Utilitário auxiliar de exploração do catálogo Calibre
├── extrator.py                   # Extração de metadados, playlists, legendas e áudio (yt-dlp + Groq Whisper)
├── llm_cliente.py                # Cliente LLM com retry/backoff e cadeia de fallback (Gemini/Groq/DIT.ai)
├── lote_processamento.py         # Processamento em lote e estatísticas
├── main.py                       # Ponto de entrada CLI (`--calibre`, `--zotero`, `--estado-pipeline`, coleções, fios, etc.)
├── map_reduce.py                 # Pipeline Map-Reduce para vídeos longos contínuos
├── menu_cli.py                   # Menu interativo de terminal (opções 1–14)
├── models.py                     # Esquemas Pydantic para Structured Outputs e ColecaoMOC
├── pkm_grouping_threads.py       # Motor de travessia e agrupamento por fios de meada
├── README.md                     # Documentação do projeto
├── regras.py                     # Regras puras de decisão (ex.: salto por histórico)
├── scripts/
│   └── listar-modelos.py
├── servicos.py                   # Camada de serviços (vídeos, coleções, histórico, observabilidade e catálogos)
├── sincronizacao_obras_estado.py # Gestão de estado incremental da sincronização de obras
├── som-para-txt.py               # Utilitário auxiliar de transcrição local via faster-whisper
├── utils.py                      # Validadores de nomes de pessoas, organizações e utilitários
├── vault_writer.py               # Fachada de compatibilidade para escrita no cofre Obsidian
├── pyproject.toml                # Configuração do projeto, dependências, pytest e ty
├── vault/
│   ├── __init__.py
│   ├── actualizar_fichas_obras.py # Reconciliação de fichas de obras com Calibre/Zotero
│   ├── canais.py                 # Notas-índice por canal em Videos/Canais/
│   ├── colecoes.py               # MOCs, notas numeradas e diários de coleções/playlists/disciplinas/séries
│   ├── conferencias.py           # Palestras individuais, MOC e diário de conferências
│   ├── core.py                   # Orquestração central, escrita atómica e delegação para writers especializados
│   ├── diario.py                 # Gestão de notas diárias (`YYYY-MM-DD.md`) e resumos em MOCs
│   ├── entidades.py              # Notas de Pessoas, Organizações, Livros/Obras (+ Calibre/Zotero), Temas e Artefactos
│   ├── markdown_utils.py         # Utilitários puros de YAML, nomes Windows/Obsidian, links e secções manuais
│   └── videos.py                 # Notas de vídeo e resolução de vídeos citados
├── zotero_catalogo.py            # Leitura em snapshot (read-only) do catálogo Zotero
├── zotero_enriquecimento.py      # Cruzamento de obras/artigos citados com o catálogo Zotero
└── tests/                        # Suíte pytest (231+ testes: unitários, integração, CLI e AppTest Streamlit)
```

## 🗂️ Cofre Obsidian

```
Videos/ (inclui Videos/Canais/ e subpastas por conferência ou coleção com respetivo MOC)
Pessoas/, Organizações/, Livros/, Temas/, Artefactos/
historico_processados.json — registo atómico dos vídeos integrados
.canonicalizacao/ — estado por cofre, gerado automaticamente:
  aliases.yaml — dicionário de aliases (aprendido ao longo do tempo)
  decisoes.jsonl — auditoria de cada fusão
  revisao.md — pares ambíguos para confirmação manual
.cache_llm/ — cache de respostas LLM e estado persistido do pipeline (`EstadoPipeline`)
.fios_meada/ — estado retomável da travessia de fios de vídeos citados
logs/ — registos de execução (`yt_obsidian.log`)
YYYY-MM-DD.md (Notas diárias)
```
