# Arquitetura — `yt2obsidian` (`youtube-to-obsidian-pkm`)

Este documento descreve a arquitetura atual do projeto **YouTube → Obsidian PKM**, refletindo a organização dos módulos, o fluxo de dados, os contratos de domínio, a resiliência de chamadas a LLMs e a persistência no cofre Obsidian.

---

## 1. Visão Geral

O `yt2obsidian` é uma aplicação Python (>= 3.11, alvo 3.12) desenhada segundo uma **arquitetura em camadas** com separação clara entre interfaces de utilizador (**CLI** e **Streamlit**), camada de serviços, extração de conteúdos, análise estruturada via LLM, enriquecimento bibliográfico local (**Calibre** e **Zotero**) e geração de notas atómicas em Markdown para **Obsidian**.

### Princípios Arquiteturais
- **Isolamento da lógica de negócio:** tanto a CLI (`main.py`/`menu_cli.py`) como a UI web (`app.py`/`app_pages/*`) delegam a orquestração em `servicos.py`.
- **Configuração centralizada e imutável:** `config.py` expõe `AppSettings` (dataclass `frozen=True`, carregada de `.env`) com suporte para redirecionar dinamicamente o cofre (`com_vault(...)`).
- **Saídas estruturadas tipadas:** todos os contratos entre LLM, cache e escrita no cofre são validados com **Pydantic v2** (`models.py`).
- **Execução retomável e idempotente:** histórico atómico (`historico_processados.json`), estado de pipeline por vídeo (`EstadoPipeline`), cache local por hash SHA-256 (`CacheLocalLLM`) e estado de fios em `.fios_meada/`.
- **Resiliência a falhas de API e quota:** retry com backoff exponencial, jitter e `Retry-After`, seguido de cadeia de fallback multi-fornecedor (**Gemini → Gemini Lite → Groq → DIT.ai**).

---

## 2. Diagrama de Arquitetura de Alto Nível

```mermaid
flowchart TB
    subgraph UI["Camada de Apresentação"]
        CLI["CLI & Menu Interativo<br/>main.py · menu_cli.py"]
        WEB["Interface Web Streamlit<br/>app.py · ui_shared.py · app_pages/*"]
    end

    subgraph SVC["Camada de Serviços & Orquestração"]
        SERV["Orquestrador de Serviços<br/>servicos.py"]
        LOTE["Processamento em Lote<br/>lote_processamento.py"]
        REGRAS["Regras Puras<br/>regras.py"]
        FIOS["Fios de Meada / Travessia<br/>pkm_grouping_threads.py"]
        SYNC_ST["Estado Sincronização Obras<br/>sincronizacao_obras_estado.py"]
    end

    subgraph EXT["Camada de Extração"]
        YTEXT["YouTubeExtractor<br/>extrator.py"]
        YTDLP["yt-dlp · youtube-transcript-api · ffmpeg"]
        WHISPER["Groq Whisper API"]
    end

    subgraph AI["Camada de Inteligência & Canonicalização"]
        ANALYZER["VideoAnalyzer<br/>analyzer.py"]
        SCOUT["Scout de Conferências<br/>conferencias_scout.py"]
        MR["Map-Reduce Vídeos Longos<br/>map_reduce.py"]
        LLM["Cliente LLM & Fallback<br/>llm_cliente.py"]
        CANON["Canonicalizer (rapidfuzz)<br/>canonicalizer.py"]
        CACHE["CacheLocalLLM & EstadoPipeline<br/>cache_local.py"]
    end

    subgraph CAT["Camada de Catálogos Bibliográficos"]
        CAL["Calibre<br/>calibre_catalogo · calibre_enriquecimento · calibre_integracao"]
        ZOT["Zotero (snapshot read-only)<br/>zotero_catalogo · zotero_enriquecimento"]
    end

    subgraph VAULT["Camada de Persistência Obsidian"]
        FACADE["Fachada<br/>vault_writer.py"]
        VCORE["vault/core.py · vault/markdown_utils.py"]
        VMODS["vault/videos · conferencias · colecoes · diario · entidades · canais · actualizar_fichas_obras"]
    end

    subgraph DATA["Armazenamento & Serviços Externos"]
        OBS[("Cofre Obsidian<br/>Videos/, Pessoas/, Livros/,<br/>Temas/, Artefactos/, Organizações/")]
        STATE[("Estado & Caches Locais<br/>.cache_llm/ · .cache/ · .canonicalizacao/<br/>.fios_meada/ · historico_processados.json")]
        APIS[("APIs Externas<br/>Google Gemini · Groq · DIT.ai · YouTube")]
        LIBS[("Bibliotecas Locais<br/>Calibre metadata.db · Zotero zotero.sqlite")]
    end

    CLI --> SERV
    CLI --> LOTE
    WEB --> SERV
    WEB --> LOTE

    LOTE --> SERV
    SERV --> REGRAS
    SERV --> FIOS
    SERV --> YTEXT
    SERV --> ANALYZER
    SERV --> FACADE
    SERV --> CAL
    SERV --> ZOT

    YTEXT --> YTDLP
    YTEXT --> WHISPER
    YTDLP --> APIS
    WHISPER --> APIS

    ANALYZER --> SCOUT
    ANALYZER --> MR
    ANALYZER --> LLM
    ANALYZER --> CANON
    ANALYZER --> CACHE
    LLM --> APIS
    CACHE --> STATE
    CANON --> STATE

    CAL --> LIBS
    CAL --> STATE
    ZOT --> LIBS
    SYNC_ST --> STATE

    FACADE --> VCORE
    VCORE --> VMODS
    VMODS --> OBS
    VMODS --> CAL
    VMODS --> ZOT
    SERV --> STATE
```

---

## 3. Fluxo Principal de Processamento de Vídeo

O processamento de um vídeo individual (`servicos.processar_um_video`) segue um pipeline orientado por estado, decidindo dinamicamente entre análise direta, **Map-Reduce** (vídeo longo contínuo) ou **Scout + Palestras** (conferência multi-orador):

```mermaid
flowchart TD
    IN["URL do YouTube"] --> HIST{"Já está no histórico<br/>e sem --forcar?"}
    HIST -- Sim --> SKIP["Saltar vídeo (regras.deve_saltar)"]
    HIST -- Não --> META["Extrair metadados e legendas<br/>(extrator.py)"]

    META --> HAS_SUB{"Legendas disponíveis?"}
    HAS_SUB -- Sim --> DUR
    HAS_SUB -- Não --> AUDIO["Download áudio (yt-dlp + ffmpeg)<br/>→ Groq Whisper (fallback: áudio Gemini)"]
    AUDIO --> DUR

    DUR{"Duração >= LIMIAR_VIDEO_LONGO<br/>ou modo --split?"}
    DUR -- "Não (ou --unico curto)" --> DIRECT["Análise Direta LLM<br/>→ AnaliseVideo"]
    DUR -- "Sim" --> MODE{"Modo Conferência?"}

    MODE -- "--unico" --> MR["Map-Reduce (map_reduce.py)<br/>Fatiamento ~30 min → SegmentoAnalise[]<br/>→ SinteseGlobal"]
    MODE -- "Automático / --split" --> SCOUT["Scout (conferencias_scout.py)<br/>→ AgendaScout"]

    SCOUT --> ISCONF{"eh_conferencia == True<br/>(ou --split)?"}
    ISCONF -- Sim --> PAL["Análise por Palestra<br/>→ PalestraAnalise[]"]
    ISCONF -- Não --> MR

    DIRECT --> CANON["Canonicalização de Entidades<br/>(canonicalizer.py)"]
    MR --> CANON
    PAL --> CANON

    CANON --> ENRICH["Enriquecimento Bibliográfico<br/>Calibre + Zotero (opcional)"]
    ENRICH --> WRITE["Escrita no Cofre Obsidian<br/>(vault/core, videos, conferencias, entidades, canais)"]
    WRITE --> DIARIO["Atualizar Nota Diária (YYYY-MM-DD.md)<br/>e Histórico Atómico (historico_processados.json)"]
```

---

## 4. Resiliência: Fallback LLM, Transcrição e Cache

### 4.1 Cadeia de Fallback LLM (`llm_cliente.py`)
Para chamadas textuais com *Structured Outputs*, a execução percorre a cadeia de fallback automaticamente quando a quota se esgota (`QuotaExhaustedError` / HTTP `429 RESOURCE_EXHAUSTED`):

```mermaid
flowchart LR
    REQ["Prompt + Schema Pydantic"] --> CACHE{"Hit em CacheLocalLLM?<br/>(.cache_llm/*.json)"}
    CACHE -- Sim --> RET["Devolver objeto Pydantic"]
    CACHE -- Não --> G1["1. Gemini Principal<br/>(retry + backoff exponencial)"]
    G1 -- "429 / Quota" --> G2["2. Gemini Lite<br/>(FALLBACK_MODEL)"]
    G2 -- "429 / Quota" --> GRQ["3. Groq<br/>(OpenAI-compatible)"]
    GRQ -- "Erro / Indisponível" --> DIT["4. DIT.ai<br/>(OpenAI-compatible)"]
    G1 -- Sucesso --> SAVE["Gravar em CacheLocalLLM"]
    G2 -- Sucesso --> SAVE
    GRQ -- Sucesso --> SAVE
    DIT -- Sucesso --> SAVE
    SAVE --> RET
```

- **Erros transitórios** (`500`, `503`, `504`, `timeout`, `DeadlineExceeded`) e **limites temporários `429` (RPM/TPM)** acionam *retry* com backoff exponencial (`GEMINI_BACKOFF_BASE_429` para `429`), *jitter* configurável e respeito pelo tempo sugerido pela API (`Retry-After`, `retryDelay`, `Please retry in Xs`).
- **Quota diária esgotada** (`PerDay`, `RequestsPerDay`, `daily`) ou `429` persistente após esgotar `GEMINI_MAX_TENTATIVAS` levanta `QuotaExhaustedError` imediatamente e aciona o fallback.
- **Anexos não textuais** (ex.: ficheiro de áudio enviado ao Gemini) não são encaminhados para fornecedores apenas textuais.
- **Estado retomável (`EstadoPipeline`):** cada vídeo guarda os passos já concluídos (`metadados`, `scout`, `analisar`, `escrever_nota`) e sinaliza execuções degradadas (ex.: síntese global por consolidação local).

### 4.2 Cadeia de Transcrição (`extrator.py`)
1. `youtube-transcript-api` (legendas oficiais ou geradas, seguindo idiomas preferenciais).
2. Download de áudio com `yt-dlp` + `ffmpeg` para pasta temporária dedicada (`yt_obsidian_audio`).
3. Transcrição via **Groq Whisper** (com fatiamento automático em blocos de 10 minutos quando o ficheiro excede 24 MB).
4. Fallback final: envio direto do ficheiro de áudio para o Gemini.

---

## 5. Fluxos Avançados: Coleções e Fios de Meada

### 5.1 Sequência de Processamento de Coleções (`servicos.processar_colecao`)
Suporta playlists, disciplinas e séries com planeamento prévio (apenas MOC) ou execução incremental retomável (`--processar-videos --max-videos N`). Os resumos individuais são agregados no próprio MOC (`## 🗂️ Resumos dos Vídeos`) para manter o diário `YYYY-MM-DD.md` limpo.

```mermaid
sequenceDiagram
    actor User as Utilizador (CLI / Streamlit)
    participant Svc as servicos.processar_colecao
    participant Ext as YouTubeExtractor
    participant CW as ColecoesWriter
    participant Pipe as processar_um_video
    participant Hist as historico_processados.json

    User->>Svc: URL playlist + flags (tipo, codigo_pasta, max_videos, saltar_bonus)
    Svc->>Ext: extrair_playlist(url)
    Ext-->>Svc: metadados + lista ordenada de itens
    Svc->>CW: construir_colecao_moc(...) + cruzar com Hist
    alt processar_videos == False (modo planeamento)
        Svc->>CW: salvar_ou_atualizar_moc(registar_diario=True)
        CW-->>User: MOC criado/atualizado (itens pendentes)
    else processar_videos == True (modo incremental)
        Svc->>CW: salvar_ou_atualizar_moc(registar_diario=False)
        loop Para cada item em colecao.itens (até max_videos)
            alt item é bónus e saltar_bonus == True
                Svc->>CW: marcar estado="ignorado" e atualizar MOC
            else item já processado e sem --forcar
                Svc->>Svc: saltar item
            else item pendente
                Svc->>Pipe: processar_um_video(pasta_destino=pasta_colecao, prefixo_nota, registar_diario=False, caminho_destino_resumo=caminho_moc)
                Pipe->>Hist: atualizar histórico atómico
                Pipe-->>Svc: sucesso / falha
                Svc->>CW: vincular_nota_individual() + atualizar estado no MOC
            end
        end
        Note over Svc,CW: Bloco finally garante atualização final mesmo se interrompido
        Svc->>CW: salvar_ou_atualizar_moc(modo_diario=início|continuacao, registar_diario=True)
        CW-->>User: Caminho do MOC atualizado
    end
```

### 5.2 Sequência de Fios de Meada e Cadeias Reticulares (`servicos.processar_fio_mesmo_canal`)
Segue automaticamente vídeos citados **do mesmo canal** até `max_depth` camadas, persistindo o estado em `<vault>/.fios_meada/fio_<root_id>.json` após cada nó (retomável entre sessões), aplicando uma pausa configurável (`PAUSA_ENTRE_VIDEOS_FIO_SEGUNDOS`, `--pausa-fio` ou UI Streamlit) apenas antes de vídeos novos quando já foi processado pelo menos um vídeo na sessão, e reconstruindo no fim a secção `## 🕸️ Cadeia de Vídeos Citados` nas notas do cofre.

```mermaid
sequenceDiagram
    actor User as Utilizador (CLI / Streamlit)
    participant Svc as processar_fio_mesmo_canal
    participant Eng as run_resumable_thread
    participant Store as JsonThreadStateStore (.fios_meada/)
    participant Pipe as processar_um_video
    participant Vault as atualizar_cadeias_citacoes

    User->>Svc: URL raiz + max_depth + max_videos
    Svc->>Eng: iniciar/retomar fio (thread_id="fio_<root_id>")
    Eng->>Store: load(thread_id)
    loop Enquanto houver nós na fila (BFS/profundidade <= max_depth)
        alt limite max_videos atingido
            Svc-->>Eng: _LimiteSessaoFio (mantém próximo nó pendente)
        else nó válido
            Eng->>Pipe: processar_um_video(url_no, profundidade_citacoes=max_depth)
            Pipe-->>Eng: nota criada/confirmada
            Eng->>Svc: extract_cited_ids(video_id) (frontmatter + secção Vídeos Citados + descrição)
            loop Para cada candidato citado
                Eng->>Svc: get_channel_id(candidato)
                Note over Eng: Filtra por mesmo canal, ciclos (REF_CIRCULAR),<br/>já visitados (JA_VISITADO) e max_depth
            end
            Eng->>Store: save(ThreadState) após cada nó
        end
    end
    Note over Svc,Vault: Bloco finally executa sempre quando prof_max >= 2
    Svc->>Vault: atualizar_cadeias_citacoes_no_cofre(pasta_videos, max_depth)
    Vault-->>User: ThreadState + estatísticas de cadeias atualizadas
```

---

## 6. Detalhe Técnico: Canonicalização e Escrita Segura no Cofre

### 6.1 Motor de Canonicalização (`canonicalizer.py`)
Aplicado no pós-processamento para os 5 tipos de entidade (`pessoa`, `artefacto`, `obra`, `organizacao`, `tema`), o `Canonicalizer` resolve variantes ortográficas e erros de ASR antes da escrita no cofre:

1. **Normalização (`norm`):** remoção de diacríticos (`NFKD`), minúsculas, substituição de pontuação por espaço e colapso de espaços múltiplos.
2. **Resolução em 4 níveis (`_resolver`):**
   - **Via 1 (Lookup exato/alias):** consulta direta em `_lookup[tipo]` carregado de `aliases.yaml` (`exato` ou `alias`).
   - **Via 1.5 (Normalização contra canónicos):** deteta variantes que colapsam sob `norm()` (ex.: `"Fine-Tuning"` vs. `"Fine Tuning"`, `"GPT-4o"` vs. `"GPT 4o"`).
   - **Via 2 (Fuzzy matching com `rapidfuzz`):** usa `fuzz.token_sort_ratio` sobre candidatos filtrados por *blocking* opcional pelo último token (`chave_bloqueio`, ex.: apelido em pessoas):
     - `score >= CANON_THRESHOLD_FUSAO_AUTO` (por omissão **95**): funde automaticamente e, se `aprender_aliases=True`, regista o termo bruto em `aliases.yaml`.
     - `CANON_THRESHOLD_REVISAO <= score < CANON_THRESHOLD_FUSAO_AUTO` (por omissão **85–94**): **não funde automaticamente**; devolve o termo original como *fallback* e adiciona o par ambíguo à fila de revisão em `revisao.md`.
   - **Via 3 (Fallback):** entidade inédita aceite como novo canónico.
3. **Auditoria, deduplicação e rotação (`gravar`):**
   - `aliases.yaml`: reescrito com chaves ordenadas (suporta lista simples de aliases ou objeto `{aliases, observacao}`).
   - `decisoes.jsonl`: grava apenas decisões inéditas ou com mudança de estado para `(tipo, raw)` e aplica rotação automática ao atingir `DECISOES_MAX_BYTES` (**2 MB**, mantendo até `DECISOES_MAX_BACKUPS = 3` ficheiros `decisoes.1.jsonl`..`decisoes.3.jsonl`).
   - `revisao.md`: deduplica pela assinatura `- **tipo**: \`raw\` → \`canonical\`` (ignorando oscilações de score) e pode ser resolvido interativamente na página **Manutenção** do Streamlit.

### 6.2 Escrita Segura, YAML e Preservação de Conteúdo (`vault/core.py`, `vault/markdown_utils.py`, `vault/diario.py` & `vault/colecoes.py`)
Para evitar corrupção de notas, quebra de `[[wikilinks]]` ou perda de edições manuais do utilizador no Obsidian:

- **Sanitização de nomes de ficheiro (`limpar_nome_ficheiro`):**
  - Remove caracteres de controlo e inválidos no Windows (`< > : " / \ | ? *`).
  - Substitui `[` e `]` por ` - `, remove `#` e converte `^` e `~` em `-` (caracteres com significado especial em wikilinks do Obsidian).
  - Protege nomes reservados do Windows (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`) prefixando `_`.
  - Limita a **120 caracteres**, preservando no final marcadores de sequência (`Cap. N`, `Parte N`, `Ep. N`) quando o título original é truncado.
- **Serialização YAML defensiva (`_escapar_yaml_str`, `_yaml_lista`):**
  - Escapa barras invertidas, aspas duplas e quebras de linha em strings de frontmatter.
  - Emite listas sempre em formato de bloco YAML (`chave: []` quando vazias) para evitar conflitos de sintaxe como `[[[Entidade]]]`.
- **Escrita atómica tolerante a locks no Windows (`_escrever_atomico`):**
  - Sanitiza `~` no corpo Markdown para `-`, preservando intactos os `~` dentro de URLs (`http://`, `https://`, `calibre://`).
  - Escreve em ficheiro temporário na mesma pasta (`.tmp` UTF-8 com `\n` e `os.fsync`) e promove via `os.replace`.
  - Em caso de `PermissionError` (bloqueio momentâneo do Obsidian ou sincronização cloud no Windows), faz até **5 tentativas** com espera progressiva (`0.15s * tentativa`) antes de recorrer a escrita direta.
- **Preservação de secções manuais e notas pré-existentes (`_extrair_seccoes_manuais`, `_extrair_conteudo_preexistente`):**
  - Ao reprocessar uma nota ou atualizar um MOC, todas as secções H2 (`## ...`) que não pertencem ao conjunto de secções geradas automaticamente (`_SECCOES_GERADAS_PADRAO` / `_SECCOES_MOC_GERADAS`) são extraídas, deduplicadas e reanexadas no fim do ficheiro.
  - Se o ficheiro alvo for uma nota antiga criada manualmente pelo utilizador (sem secções geradas), o preâmbulo livre anterior a qualquer H2 é preservado sob `## 📝 Notas Pré-existentes`.
  - Nos MOCs de coleções, os blocos de resumo em `## 🗂️ Resumos dos Vídeos` são indexados por `video_id` para atualização idempotente sem duplicação.

---

## 7. Modelo de Dados (`models.py`)

Todos os modelos são classes **Pydantic v2** usadas quer para *Structured Outputs* dos LLMs quer para serialização em cache e estado:

| Modelo | Finalidade |
|---|---|
| `AnaliseVideo` | Resultado estruturado completo de um vídeo (resumo, takeaways, métricas, tensões/riscos, agenda, links, capítulos, temas, pessoas, obras, organizações, artefactos e vídeos citados). |
| `SegmentoAnalise` / `SinteseGlobal` | Blocos intermédios (*Map*) e consolidação transversal (*Reduce*) de vídeos longos contínuos. |
| `AgendaScout` / `SessaoScout` | Deteção de conferência (`eh_conferencia`) e agenda cronológica de palestras com timestamps e oradores. |
| `PalestraAnalise` | Análise estruturada de uma palestra individual dentro de uma conferência. |
| `PessoaMencionada` | Pessoa com nome completo canónico e mini-biografia/papel. |
| `ObraCitada` | Livro, artigo, paper ou ensaio no título original, com autores, contexto e DOI opcional. |
| `ArtefactoIA` | Modelo, framework, ferramenta, agente, técnica, hardware, plataforma ou dataset (`SubtipoArtefacto`) com fabricante e descrição. |
| `VideoCitado` | Vídeo referenciado no conteúdo/descrição (título, canal/orador, URL/ID explícito e contexto). |
| `EstadoPipeline` / `ScoutResultado` | Estado persistente por vídeo para retoma após interrupções ou esgotamento de quota. |
| `ColecaoMOC` / `ItemColecao` | Estrutura de playlists, disciplinas (`disciplina`) ou séries (`serie`), com ordenação, itens bónus e estado (`pendente`, `processado`, `ignorado`, `erro`). |

---

## 8. Mapa de Módulos por Camada

### 8.1 Apresentação (CLI & Web)
| Ficheiro | Responsabilidade |
|---|---|
| `main.py` | Ponto de entrada CLI (`argparse`): vídeo único, `--lista`, coleções, `--seguir-fio`, `--sincronizar-obras`, `--atualizar-cadeia-citacoes`, `--estado-pipeline` (`--apenas-problemas`), flags de cache e seleção `--calibre`/`--zotero`. |
| `menu_cli.py` | Menu interativo de terminal (opções `1` a `14` com numeração estável). |
| `app.py` | Ponto de entrada da interface web **Streamlit** (`st.navigation` no topo, 5 páginas). |
| `ui_shared.py` | Estado partilhado de sessão (`st.session_state`), validação de cofre, cache de catálogos (`@st.cache_resource`) e helpers comuns. |
| `app_pages/videos.py` | Submissão de um ou vários URLs e modo de seguimento de fios do mesmo canal. |
| `app_pages/colecoes.py` | Criação de MOC e processamento incremental de playlists, disciplinas e séries. |
| `app_pages/manutencao.py` | Sincronização de obras (Calibre/Zotero), atualização de cadeias de citações e revisão interativa de `revisao.md`. |
| `app_pages/historico.py` | Consulta/pesquisa do histórico integrado (com pré-visualização Markdown e abertura via `obsidian://open`) e vista de observabilidade **Estado do pipeline** (métricas, filtros, passos, degradados e erros). |
| `app_pages/configuracao.py` | Configuração do cofre, bibliotecas Calibre/Zotero, opções globais e diagnóstico de integrações. |

### 8.2 Serviços, Orquestração e Regras
| Ficheiro | Responsabilidade |
|---|---|
| `servicos.py` | Camada de serviços principal: `processar_um_video`, `processar_colecao`, `processar_fio_mesmo_canal`, `atualizar_cadeias_citacoes`, histórico atómico (`tempfile` + `os.replace`) e resolução de catálogos. |
| `lote_processamento.py` | Execução em lote de URLs, classificação de resultados (`integrado`, `degradado`, `ignorado`, `falha`) e estatísticas agregadas (`EstatisticasLote`). |
| `regras.py` | Regras puras de decisão sem efeitos secundários no import (ex.: `deve_saltar`). |
| `pkm_grouping_threads.py` | Motor de travessia de fios de vídeos citados (`run_resumable_thread`, deteção de ciclos, filtro por canal, limite de profundidade e persistência `JsonThreadStateStore`). |
| `sincronizacao_obras_estado.py` | Persistência da última sincronização incremental de obras (`.cache/ultima_sincronizacao_obras.json`). |
| `config.py` | `AppSettings`, carregamento de `.env`, constantes de pastas e configurações Calibre/Zotero/LLM/Canonicalização. |
| `utils.py` | Logging, captura/emissão de progresso, validação de nomes de pessoas/organizações e verificação assíncrona de links HTTP. |

### 8.3 Extração e Análise LLM
| Ficheiro | Responsabilidade |
|---|---|
| `extrator.py` | `YouTubeExtractor`: metadados e playlists (`yt-dlp`), legendas (`youtube-transcript-api`), download de áudio (`ffmpeg`) e transcrição via Groq Whisper. |
| `analyzer.py` | `VideoAnalyzer`: orquestra prompts comuns (`INSTRUCOES_EXTRACAO_COMUNS`), análise direta, delegação para Scout/Map-Reduce e pós-processamento com `Canonicalizer`. |
| `llm_cliente.py` | Retry/backoff, `QuotaExhaustedError` e cadeia de fallback Gemini → Gemini Lite → Groq → DIT.ai. |
| `conferencias_scout.py` | Preparação de contexto (capítulos ou transcrição em janelas de 30s), execução do Scout e análise individual de palestras. |
| `map_reduce.py` | Fatiamento de transcrições/áudio em chunks (~30 min, respeitando capítulos), análise por segmento com pausa configurável entre blocos (`PAUSA_ENTRE_BLOCOS_SEGUNDOS`) e síntese global com fallback local. |
| `cache_local.py` | `CacheLocalLLM` (armazenamento JSON indexado por SHA-256) e `GestorEstadoPipeline` (incluindo `listar_estados()` para observabilidade). |
| `canonicalizer.py` | Resolução determinística de entidades em 3 etapas: normalização → `aliases.yaml` → fuzzy matching (`rapidfuzz`) com *blocking* por último token; auditoria em `decisoes.jsonl` e fila de revisão em `revisao.md`. |

### 8.4 Enriquecimento Bibliográfico (Calibre & Zotero)
| Ficheiro | Responsabilidade |
|---|---|
| `calibre_catalogo.py` | Leitura do catálogo Calibre (`metadata.db`) e geração/leitura de snapshots JSON em `.cache/`. |
| `calibre_enriquecimento.py` | Cruzamento de obras citadas com o catálogo Calibre e geração de links `calibre://`. |
| `calibre_integracao.py` | Resolução resiliente do contexto Calibre (com fallback para snapshot em cache se a biblioteca estiver offline). |
| `zotero_catalogo.py` | Leitura segura de `zotero.sqlite` via cópia temporária (*snapshot read-only*) para evitar *locks* do Zotero em execução. |
| `zotero_enriquecimento.py` | Cruzamento de artigos/papers/livros/páginas web citados com o catálogo Zotero e respetivos anexos PDF (ou snapshots HTML quando não há PDF). |

### 8.5 Escrita no Cofre Obsidian (`vault_writer.py` & `vault/`)
| Ficheiro | Responsabilidade |
|---|---|
| `vault_writer.py` | Fachada de compatibilidade que re-exporta `ObsidianVaultWriter` e utilitários públicos. |
| `vault/core.py` | Orquestrador central magro: escrita atómica tolerante a locks no Windows, ponte de enriquecimento Calibre, persistência de entidades relacionadas e delegação para writers especializados. |
| `vault/markdown_utils.py` | Utilitários puros de YAML, Markdown, sanitização de nomes para Windows/`[[wikilinks]]`, validação assíncrona de links e preservação de secções manuais/notas pré-existentes. |
| `vault/diario.py` | `DiarioWriter`: formatação de entradas de diário (`YYYY-MM-DD.md`), inserção antes de `# Resenha do dia` e upsert de resumos em MOCs de coleções. |
| `vault/videos.py` | Geração de notas de vídeo, resolução de vídeos citados contra o histórico e construção da árvore `## 🕸️ Cadeia de Vídeos Citados`. |
| `vault/conferencias.py` | Geração de subpastas de conferência, notas individuais por palestra, MOC da conferência e registo diário. |
| `vault/colecoes.py` | `ColecoesWriter` e `construir_colecao_moc`: MOCs com tabela de progresso, notas numeradas e suporte a itens bónus. |
| `vault/entidades.py` | Criação e atualização incremental de notas em `Pessoas/`, `Organizações/`, `Livros/` (com blocos Calibre/Zotero), `Temas/` e `Artefactos/`. |
| `vault/canais.py` | Notas-índice agregadoras por canal em `Videos/Canais/`. |
| `vault/actualizar_fichas_obras.py` | Reconciliação em lote de fichas em `Livros/` com os catálogos Calibre e Zotero (suporta `--dry-run`). |

### 8.6 Scripts Auxiliares e Testes
- `scripts/`: utilitários pontuais de manutenção e diagnóstico (`avaliar_potenciais_duplocados.py`, `fundir_duplicados_obras.py`, `sanitizar_nomes_obsidian.py`, `explorar_zotero.py`, `listar-modelos*.py`, `resumir-projecto.py`).
- `explorar_calibre.py` e `som-para-txt.py`: utilitários standalone (exploração Calibre e transcrição local com `faster-whisper`).
- `tests/`: suíte `pytest` (unitários, integração, regressão de prompts, CLI e testes de interface Streamlit via `AppTest`).

---

## 9. Estrutura do Cofre Obsidian e Ficheiros de Estado

```text
<OBSIDIAN_VAULT_PATH>/
├── Videos/
│   ├── <Título do Vídeo>.md
│   ├── Canais/
│   │   └── <Canal>.md
│   ├── <Nome da Conferência>/
│   │   ├── <Nome da Conferência>.md        # MOC da conferência
│   │   └── <Palestra>.md
│   └── <Código/Nome da Coleção>/
│       ├── <Coleção>.md                    # MOC da playlist/disciplina/série
│       └── Lição 01 - <Título>.md
├── Pessoas/
├── Organizações/
├── Livros/                                 # Enriquecido com blocos Calibre e Zotero
├── Temas/
├── Artefactos/
├── YYYY-MM-DD.md                           # Notas diárias (resumos / progresso)
├── historico_processados.json              # Registo atómico de vídeos integrados
├── .canonicalizacao/
│   ├── aliases.yaml                        # Dicionário de aliases aprendido
│   ├── decisoes.jsonl                      # Auditoria de fusões (com rotação por tamanho)
│   └── revisao.md                          # Pares ambíguos para revisão manual/UI
├── .cache_llm/                             # Cache JSON de respostas LLM e EstadoPipeline
├── .fios_meada/                            # Estado retomável da travessia de fios
└── logs/
    └── yt_obsidian.log
```

Na pasta do projeto, a cache de snapshots de catálogos externos e o estado de sincronização de obras residem por omissão em `.cache/`.

---

## 10. Convenções e Guardrails Técnicos

Conforme documentado em `AGENTS.md`:
- **Paridade Calibre/Zotero:** alterações na configuração ou seleção de bibliotecas devem manter simetria em `config.py`, `servicos.py`, `main.py`, `menu_cli.py`, `ui_shared.py` e `app_pages/configuracao.py`.
- **Compatibilidade com testes:** `servicos.resolver_catalogo_zotero()` deve ser invocado via atributo de módulo (`servicos.resolver_catalogo_zotero()`) sem argumentos no caso por omissão, preservando *monkeypatches* de testes existentes.
- **Estabilidade do menu CLI:** novas opções em `menu_cli.py` devem ser anexadas no fim sem renumerar as opções `1`–`14`.
- **Execução de testes sem conflito de lock do `uv`:** quando o Streamlit estiver ativo via `uv run`, executar diretamente `.venv\Scripts\python.exe -m pytest`.
