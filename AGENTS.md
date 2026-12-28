---
description: Convenções e guardrails de desenvolvimento e testes para o projeto yt2obsi (CLI + Streamlit).
---

# Regras do Projeto (`yt2obsi`)

## Execução de testes e comandos Python
- Quando a aplicação Streamlit estiver a correr via `uv run streamlit run app.py`, o `uv` mantém um lock na cache (`AppData\Local\uv\cache\.lock`).
- Para correr testes ou scripts sem conflitos de lock, usar diretamente o interpretador da `.venv`:
  `.venv\Scripts\python.exe -m pytest ...`

## Compatibilidade com testes existentes
- **Monkeypatches em `servicos.resolver_catalogo_zotero`**: Vários testes substituem `resolver_catalogo_zotero` por `lambda: None` (0 argumentos). Em `ui_shared.py` e nos pontos de entrada, importar o módulo `servicos` (não fazer binding estático da função) e chamar `servicos.resolver_catalogo_zotero()` sem argumentos quando for usada a configuração por omissão.
- **Numeração do menu interativo (`menu_cli.py`)**: Os testes automatizados dependem dos números atuais das opções (`1` a `14`). Ao adicionar novas opções ao menu, acrescentá-las sempre no fim sem renumerar as existentes.

## Testes Streamlit (`AppTest`)
- `streamlit.testing.v1.AppTest` não expõe o atributo `at.badge` (lança `AttributeError`). Para verificar elementos `st.badge(...)`, inspecionar `at.markdown` em conjunto com `at.session_state` ou `at.caption`.

## Padrão de catálogos externos (Calibre e Zotero)
- Manter paridade entre Calibre e Zotero ao alterar configuração ou seleção de bases de dados:
  - `config.py`: `Biblioteca*Config`, `BIBLIOTECA_*_PADRAO`, `BIBLIOTECAS_*_CONHECIDAS`
  - `servicos.py`: `resolver_biblioteca_*` e resolução resiliente do catálogo
  - CLI: argumentos em `main.py` (`--calibre`/`-c`, `--zotero`/`-z`) e opções no menu em `menu_cli.py`
  - Streamlit: estado/seletores em `ui_shared.py` e `app_pages/configuracao.py`
