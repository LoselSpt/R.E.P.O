---
type: comunidade
layer: community
status: ativo
weight: 0.474
confidence: 0.96
members: 25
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
  - funil-vagas
---
# Comunidade — Funil de Vagas

> Sumário de comunidade sintetizado automaticamente (GraphRAG leve) por `zaedro_brain.py sync-dashboard`. Não edite à mão.

Triagem ATS, timing de candidatura, canais (indicação/InMail), vetos de agregadores e o loop evaluate-job → log-feedback.

## Síntese
- **Membros:** `25` (aprendizado: 5 · decisao: 5 · dominio: 1 · evidencia: 5 · feedback: 2 · restricao: 4 · simulacao: 2 · skill: 1)
- **Peso médio:** `+0.47` · **Confiança média:** `96%`
- **Sinal excitatório mais forte:** [[Campanha_Emprego]] (`+1.00` · `100%`)
- **Veto mais forte:** [[Zero_Match_Stack]] (`-1.00`)

## Cadeias Multi-hop (Relações Tipadas)
- [[Bug_Mascara_Monetaria]] —`inhibits`→ [[ATS_Triagem_Humana]] —`supports`→ [[Campanha_Vagas_ATS]]
- [[Bug_Mascara_Monetaria]] —`inhibits`→ [[ATS_Triagem_Humana]] —`supports`→ [[Protocolo_Salarial_Blindado]]
- [[Bug_Mascara_Monetaria]] —`causes`→ [[Protocolo_Salarial_Blindado]] —`supports`→ [[Campanha_Emprego]]
- [[Disparo_Massa_Cego]] —`inhibits`→ [[Campanha_Vagas_ATS]] —`causes`→ [[Priorizar_Vagas_Recentes_25h]]
- [[Disparo_Massa_Cego]] —`inhibits`→ [[Campanha_Vagas_ATS]] —`causes`→ [[Proibir_Agregadores_Jobgether]]
- [[Disparo_Massa_Cego]] —`inhibits`→ [[Campanha_Vagas_ATS]] —`causes`→ [[Protocolo_Salarial_Blindado]]
- [[Disparo_Massa_Cego]] —`inhibits`→ [[Campanha_Vagas_ATS]] —`causes`→ [[Regra_80_20_Senioridade]]
- [[Disparo_Massa_Cego]] —`causes`→ [[Proibir_Agregadores_Jobgether]] —`supports`→ [[Campanha_Emprego]]
- [[Evidencia_Ashby_Funil_Volume]] —`evidence_for`→ [[ATS_Triagem_Humana]] —`supports`→ [[Campanha_Vagas_ATS]]
- [[Evidencia_Ashby_Funil_Volume]] —`evidence_for`→ [[ATS_Triagem_Humana]] —`supports`→ [[Protocolo_Salarial_Blindado]]
- [[Evidencia_Ashby_Funil_Volume]] —`evidence_for`→ [[Disparo_Massa_Cego]] —`inhibits`→ [[Campanha_Vagas_ATS]]
- [[Evidencia_Ashby_Funil_Volume]] —`evidence_for`→ [[Disparo_Massa_Cego]] —`causes`→ [[Proibir_Agregadores_Jobgether]]

## Membros
| Nó | Tipo | Peso | Confiança |
|---|---|---:|---:|
| [[Referrals_Multiplicador_10x]] | `aprendizado` | `+0.95` | `98%` |
| [[Timing_Primeiras_24h]] | `aprendizado` | `+0.90` | `95%` |
| [[ATS_Triagem_Humana]] | `aprendizado` | `+0.85` | `98%` |
| [[Formula_XYZ_30_Segundos]] | `aprendizado` | `+0.85` | `95%` |
| [[InHire_Ordenacao_IA]] | `aprendizado` | `+0.85` | `92%` |
| [[Proibir_Agregadores_Jobgether]] | `decisao` | `+1.00` | `98%` |
| [[Protocolo_Salarial_Blindado]] | `decisao` | `+0.95` | `97%` |
| [[Priorizar_Vagas_Recentes_25h]] | `decisao` | `+0.90` | `95%` |
| [[Regra_80_20_Senioridade]] | `decisao` | `+0.90` | `96%` |
| [[Abordagem_InMail_Cirurgica]] | `decisao` | `+0.85` | `90%` |
| [[Campanha_Emprego]] | `dominio` | `+1.00` | `100%` |
| [[Evidencia_Campanha_120_Candidaturas]] | `evidencia` | `+1.00` | `98%` |
| [[Evidencia_Ashby_Funil_Volume]] | `evidencia` | `+0.98` | `98%` |
| [[Evidencia_Greenhouse_ATS]] | `evidencia` | `+0.95` | `98%` |
| [[Evidencia_InHire_Cielo]] | `evidencia` | `+0.90` | `92%` |
| [[Evidencia_LearningCollider_30s]] | `evidencia` | `+0.90` | `95%` |
| [[Feedback_Agregadores_Zero_Retorno]] | `feedback` | `-0.80` | `98%` |
| [[Feedback_LEVTY_Confirmacao_Ativa]] | `feedback` | `+0.70` | `100%` |
| [[Zero_Match_Stack]] | `restricao` | `-1.00` | `99%` |
| [[Disparo_Massa_Cego]] | `restricao` | `-0.95` | `97%` |
| [[Bug_Mascara_Monetaria]] | `restricao` | `-0.90` | `99%` |
| [[Inflacao_Titulos_Escopo]] | `restricao` | `-0.90` | `95%` |
| [[Sim_20261218_Jobgether_Backend_Senior]] | `simulacao` | `-1.00` | `90%` |
| [[Sim_20261218_LEVTY_Trainee_Tech_2027]] | `simulacao` | `+0.97` | `90%` |
| [[Campanha_Vagas_ATS]] | `skill` | `+1.00` | `98%` |

## Consulta Dataview
```dataview
TABLE type, weight, confidence FROM outgoing([[]]) SORT weight DESC
```
