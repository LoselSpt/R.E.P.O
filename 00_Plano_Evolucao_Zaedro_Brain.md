---
type: plano
layer: hub
status: ativo
weight: 1.0
confidence: 1.0
updated: 2026-12-20
tags:
  - plano
  - arquitetura
  - roadmap
trust: user
source: vault
valid_from: 2026-12-18
valid_to: ""
recorded_at: 2026-12-18
superseded_by: ""
derived: false
last_accessed: 2026-12-20
---
# Plano de Evolução — R.E.P.O (Zaedro Brain)

Roadmap arquitetural do motor cognitivo **R.E.P.O (Rede Evolutiva Preditiva e Orquestrada)**, estruturado em fases incrementais e verificadas por testes automatizados:

## Fases Concluídas
1. **Fase 1–3 — Grafo Neural, Motor Decisório v2 & Canvas:** arquitetura de camadas em Markdown/Obsidian, vetos determinísticos, *Thompson Sampling*, *Typed Links* e espelhamento visual em `.canvas`.
2. **Fase 4 — Fundação Canônica:** `persona/core.md` como fonte única de verdade, migração segura de frontmatter temporal (`valid_from`, `valid_to`, `trust`, `superseded_by`) e gerador idempotente de adaptadores multi-cliente.
3. **Fase 5 — Servidor MCP `brain`:** exposição padronizada das ferramentas cognitivas e do prompt de persona, com paridade validada entre Claude Code e Antigravity CLI (`agy`).
4. **Fase 6 — Índice FTS5 & Compilador de Contexto:** indexação incremental em SQLite FTS5, fatiamento por seções H2/H3 e empacotamento sob orçamento de tokens (`budget_tokens`).
5. **Fase 7 — Avaliação Contínua:** *gold set* de busca (`recall@5`, `recall@10`, `MRR`), suíte anti-deriva de persona, roteiro de tarefas e modo somente leitura (`ZAEDRO_BRAIN_READONLY=1`).
6. **Fase 8 — Rotinas Autônomas Seguras:** execução agendada com locks, controle de custo/tokens, notificações via variáveis de ambiente e *kill switch* em 3 níveis.

## Conexões
- [[00_Dashboard_Zaedro]]
- [[Campanha_Emprego]]
- [[Engenharia_Backend_Java]]
- [[Qualidade_Testes_IA]]
