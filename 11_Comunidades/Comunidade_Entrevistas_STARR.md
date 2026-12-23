---
type: comunidade
layer: community
status: ativo
weight: 0.893
confidence: 0.976
members: 7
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
  - entrevistas-starr
---
# Comunidade — Entrevistas & STARR

> Sumário de comunidade sintetizado automaticamente (GraphRAG leve) por `zaedro_brain.py sync-dashboard`. Não edite à mão.

Preparação para entrevistas técnicas e comportamentais: live coding, histórias STARR, defesa de decisões e a vaga excepcional LEVTY.

## Síntese
- **Membros:** `7` (aprendizado: 4 · decisao: 1 · dominio: 1 · feedback: 1)
- **Peso médio:** `+0.89` · **Confiança média:** `98%`
- **Sinal excitatório mais forte:** [[Vaga_Excepcional_LEVTY]] (`+1.00` · `100%`)
- **Veto mais forte:** _nenhum_

## Cadeias Multi-hop (Relações Tipadas)
_Nenhuma cadeia tipada de 2 saltos dentro desta comunidade._

## Membros
| Nó | Tipo | Peso | Confiança |
|---|---|---:|---:|
| [[Referrals_Multiplicador_10x]] | `aprendizado` | `+0.95` | `98%` |
| [[Defender_Decisoes_Era_IA]] | `aprendizado` | `+0.90` | `93%` |
| [[Live_Coding_Metodo]] | `aprendizado` | `+0.90` | `97%` |
| [[Historias_STARR]] | `aprendizado` | `+0.85` | `95%` |
| [[Vaga_Excepcional_LEVTY]] | `decisao` | `+1.00` | `100%` |
| [[Entrevistas_Carreira]] | `dominio` | `+0.95` | `100%` |
| [[Feedback_LEVTY_Confirmacao_Ativa]] | `feedback` | `+0.70` | `100%` |

## Consulta Dataview
```dataview
TABLE type, weight, confidence FROM outgoing([[]]) SORT weight DESC
```
