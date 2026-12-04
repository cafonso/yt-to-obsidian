# Snapshot dos frontmatters gerados por `vault_writer.ObsidianVaultWriter`

## Pessoas (`salvar_ou_atualizar_pessoa`)

```yaml
---
tipo: pessoa
tags:
  - pessoa
aliases: []
obras:
  - "[[obra_1]]"
---
# {pessoa.nome}

> {pessoa.papel_ou_bio}

> Nota de desenho futuro: quando um autor constar na biblioteca Calibre, pode
> incluir uma secção com as obras disponíveis (ligação `calibre://...` e
> `[[Nota da Obra]]` se existir no vault).

### 📚 Obras Relacionadas:
- [[obra_1]]
> Nota de desenho futuro: secção comum para ligação ao Calibre (quando
> aplicável) e ligação `[[Pessoa]]` para o autor caso exista nota do mesmo.

### 📹 Mencionada nos Vídeos:
- {video_link}
```

## Organizações (`salvar_ou_atualizar_organizacao`)

```yaml
---
tipo: organizacao
tags:
  - organizacao
aliases: []
artefactos:
  - "[[Artefacto 1]]"
---
# {nome}

### 🧩 Artefactos:
- [[Artefacto 1]]

### 📹 Mencionada nos Vídeos:
- {video_link}
```

## Obras (`salvar_ou_atualizar_obra`)

```yaml
---
tipo: {obra.tipo.lower()}
autores:
  - "[[Autor 1]]"
tags:
  - {obra.tipo.lower()}
---
# {obra.titulo}

**Tipo:** {obra.tipo}  
**Autor(es):** {autores_str}            # "Não especificado" se vazio

> {obra.contexto}

### 📹 Mencionada nos Vídeos:
- {video_link}
```

## Temas (`salvar_ou_atualizar_tema`)

```yaml
---
tipo: tema
tags:
  - tema
---
# {tema}

### 📹 Vídeos sobre este tema:
- {video_link}
```

## Artefactos (`salvar_ou_atualizar_artefacto`)

```yaml
---
tipo: artefacto
subtipo: {subtipo}
fabricante: "[[Fabricante]]"            # ou `fabricante:` (vazio) se desconhecido
tags:
  - artefacto/{subtipo}
---
# {artefacto.nome}

**Subtipo:** {subtipo}  
**Fabricante/Autor:** [[Fabricante]]    # ou "Desconhecido" se não houver

> {artefacto.descricao}                 # bloco omitido se vazio

### 📹 Mencionado/a nos Vídeos:
- {video_link}
```

> NOTA: Este ficheiro é só um snapshot de referência para rever/ajustar o esquema
> de frontmatter (por ex. compatibilidade com Dataview/Linter). Não é usado pelo
> código em runtime.