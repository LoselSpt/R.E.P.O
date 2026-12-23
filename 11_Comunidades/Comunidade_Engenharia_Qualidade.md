---
type: comunidade
layer: community
status: ativo
weight: 0.768
confidence: 0.994
members: 14
updated: 2026-12-23
trust: verified
source: derived_sync
valid_from: 2026-12-23
valid_to: ""
recorded_at: 2026-12-23
superseded_by: ""
derived: true
last_accessed: 2026-12-23
tags:
  - comunidade
  - engenharia-qualidade
---
# Comunidade — Engenharia & Qualidade

> Sumário de comunidade sintetizado automaticamente (GraphRAG leve) por `zaedro_brain.py sync-dashboard`. Não edite à mão.

Stack back-end real, portfólio verificável, testes automatizados, segurança anti-armadilha e ferramentas do próprio cérebro (Zaedro/Obsidian).

## Síntese
- **Membros:** `14` (aprendizado: 1 · dominio: 2 · evidencia: 1 · persona: 1 · projeto: 3 · restricao: 1 · skill: 5)
- **Peso médio:** `+0.77` · **Confiança média:** `99%`
- **Sinal excitatório mais forte:** [[Contexto_Joao_Vitor]] (`+1.00` · `100%`)
- **Veto mais forte:** [[Prompt_Injection_CV]] (`-1.00`)

## Cadeias Multi-hop (Relações Tipadas)
- [[Evidencia_USENIX_Prompt_Injection]] —`evidence_for`→ [[Filtro_Anti_Armadilha_IA]] —`supports`→ [[Qualidade_Testes_IA]]
- [[Evidencia_USENIX_Prompt_Injection]] —`evidence_for`→ [[Prompt_Injection_CV]] —`inhibits`→ [[Filtro_Anti_Armadilha_IA]]
- [[Evidencia_USENIX_Prompt_Injection]] —`evidence_for`→ [[Prompt_Injection_CV]] —`inhibits`→ [[Qualidade_Testes_IA]]
- [[Projeto_AgroTracer]] —`evidence_for`→ [[Contexto_Joao_Vitor]] —`supports`→ [[Engenharia_Backend_Java]]
- [[Projeto_AgroTracer]] —`evidence_for`→ [[Stack_Nitida_E_Deploy]] —`supports`→ [[Contexto_Joao_Vitor]]
- [[Projeto_AgroTracer]] —`evidence_for`→ [[Stack_Nitida_E_Deploy]] —`supports`→ [[Engenharia_Backend_Java]]
- [[Projeto_Aura_Clinic]] —`evidence_for`→ [[Contexto_Joao_Vitor]] —`supports`→ [[Engenharia_Backend_Java]]
- [[Projeto_Aura_Clinic]] —`evidence_for`→ [[Stack_Nitida_E_Deploy]] —`supports`→ [[Contexto_Joao_Vitor]]
- [[Projeto_Aura_Clinic]] —`evidence_for`→ [[Stack_Nitida_E_Deploy]] —`supports`→ [[Engenharia_Backend_Java]]
- [[Projeto_HealthWay]] —`evidence_for`→ [[Contexto_Joao_Vitor]] —`supports`→ [[Engenharia_Backend_Java]]
- [[Projeto_HealthWay]] —`evidence_for`→ [[Stack_Nitida_E_Deploy]] —`supports`→ [[Contexto_Joao_Vitor]]
- [[Projeto_HealthWay]] —`evidence_for`→ [[Stack_Nitida_E_Deploy]] —`supports`→ [[Engenharia_Backend_Java]]

## Membros
| Nó | Tipo | Peso | Confiança |
|---|---|---:|---:|
| [[Stack_Nitida_E_Deploy]] | `aprendizado` | `+0.85` | `92%` |
| [[Engenharia_Backend_Java]] | `dominio` | `+1.00` | `100%` |
| [[Qualidade_Testes_IA]] | `dominio` | `+0.90` | `100%` |
| [[Evidencia_USENIX_Prompt_Injection]] | `evidencia` | `+0.95` | `100%` |
| [[core]] | `persona` | `+0.50` | `100%` |
| [[Projeto_AgroTracer]] | `projeto` | `+1.00` | `100%` |
| [[Projeto_Aura_Clinic]] | `projeto` | `+0.95` | `100%` |
| [[Projeto_HealthWay]] | `projeto` | `+0.85` | `100%` |
| [[Prompt_Injection_CV]] | `restricao` | `-1.00` | `100%` |
| [[Contexto_Joao_Vitor]] | `skill` | `+1.00` | `100%` |
| [[Zaedro_Orquestrador]] | `skill` | `+1.00` | `100%` |
| [[Filtro_Anti_Armadilha_IA]] | `skill` | `+0.95` | `100%` |
| [[Obsidian_Segundo_Cerebro]] | `skill` | `+0.90` | `100%` |
| [[Otimizacao_Diff_Tokens]] | `skill` | `+0.90` | `100%` |

## Consulta Dataview
```dataview
TABLE type, weight, confidence FROM outgoing([[]]) SORT weight DESC
```
