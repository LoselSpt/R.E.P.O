---
type: hub
layer: dashboard
status: ativo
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
  - hub
  - zaedro
---
# 00 — Dashboard Vivo do Zaedro (Rede de Decisão & Skills)

> **Cofre Local (Fora do Google Drive):** `<VAULT_DIR>`
> **Última sincronização:** `2026-12-23` · **Nós ativos:** `51` · **Sinapses (`[[links]]`):** `217` · **Plano:** [[00_Plano_Evolucao_Zaedro_Brain]]

## Mapa Rápido de Camadas (Legenda do Graph View)
- 🟣 **Hub Central** (`#hub`) — este painel
- 🔵 **Domínios / Entrada** (`#dominio`): [[Campanha_Emprego]] · [[Engenharia_Backend_Java]] · [[Entrevistas_Carreira]] · [[Game_Dev_Godot]] · [[Qualidade_Testes_IA]]
- 🟢 **Skills Ativas** (`#skill`): capacidades operacionais em uso
- 🟡 **Aprendizados Validados** (`#aprendizado`): evidências empíricas com peso positivo
- 🟠 **Decisões / Regras** (`#decisao`): políticas ativas derivadas das evidências
- 🔴 **Restrições / Veto** (`#restricao`): neurônios inibitórios com peso negativo
- 🔷 **Evidências / Provas** (`#evidencia`): fontes primárias e métricas reais
- 🩷 **Feedback / Retroalimentação** (`#feedback`): resultados reais e recalibração de pesos
- 💠 **Projetos / Portfólio** (`#projeto`): evidência técnica real (Aura Clinic, AgroTracer, HealthWay)
- ⚪ **Simulações Avaliadas** (`#simulacao`): logs de decisões gerados por `evaluate-job`
- 🧩 **Comunidades** (`#comunidade`): sumários sintetizados por cluster (GraphRAG leve)

---

## 📈 Motor Decisório v2 (Híbrido · Regra 15 do Google)
| Componente | Estado |
|---|---|
| **Camada 1 — Hard Vetos determinísticos** | [[Zero_Match_Stack]] · [[Proibir_Agregadores_Jobgether]] · [[Regra_80_20_Senioridade]] · [[Prompt_Injection_CV]] |
| **Camada 2 — Score** | `heuristic_ts` — pesos YAML + Thompson Sampling (ruído ∝ `1 - confidence`) · 0/30 feedbacks rotulados |
| **Calibração** | Platt Scaling (`method="sigmoid"`) · isotônica e MLP proibidas |
| **Dados de treino** | `0` feedbacks rotulados (`label` + `feature_vector`) |
| `brier_score_loss` | `—` (aguardando ≥ 30 feedbacks rotulados) |
| `log_loss` | `—` |

---

## 📥 Inbox — Pendências para Aprovação (0)
_Nenhum item pendente. As rotinas autônomas colocam aqui tudo o que exige decisão humana._

---

## 🧩 Comunidades Sintetizadas (4)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Comunidade_Entrevistas_STARR]] | `ativo` | `+0.89` | `98%` | 7 |
| [[Comunidade_Engenharia_Qualidade]] | `ativo` | `+0.77` | `99%` | 14 |
| [[Comunidade_Game_Dev_Kaedro]] | `ativo` | `+0.70` | `80%` | 2 |
| [[Comunidade_Funil_Vagas]] | `ativo` | `+0.47` | `96%` | 25 |

---

## 🟢 Skills Ativas no Momento (6)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Campanha_Vagas_ATS]] | `ativa` | `+1.00` | `98%` | 9 |
| [[Contexto_Joao_Vitor]] | `ativa` | `+1.00` | `100%` | 4 |
| [[Zaedro_Orquestrador]] | `ativa` | `+1.00` | `100%` | 4 |
| [[Filtro_Anti_Armadilha_IA]] | `ativa` | `+0.95` | `100%` | 2 |
| [[Obsidian_Segundo_Cerebro]] | `ativa` | `+0.90` | `100%` | 2 |
| [[Otimizacao_Diff_Tokens]] | `ativa` | `+0.90` | `100%` | 2 |

---

## 💠 Portfólio & Projetos Reais (4)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Projeto_AgroTracer]] | `ativo` | `+1.00` | `100%` | 7 |
| [[Projeto_Aura_Clinic]] | `ativo` | `+0.95` | `100%` | 6 |
| [[Projeto_HealthWay]] | `ativo` | `+0.85` | `100%` | 5 |
| [[Projeto_Atakan]] | `ativo` | `+0.70` | `80%` | 1 |

---

## 🟡 Aprendizados Validados (9)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Referrals_Multiplicador_10x]] | `validado` | `+0.95` | `98%` | 3 |
| [[Defender_Decisoes_Era_IA]] | `validado` | `+0.90` | `93%` | 3 |
| [[Live_Coding_Metodo]] | `validado` | `+0.90` | `97%` | 2 |
| [[Timing_Primeiras_24h]] | `validado` | `+0.90` | `95%` | 2 |
| [[ATS_Triagem_Humana]] | `validado` | `+0.85` | `98%` | 3 |
| [[Formula_XYZ_30_Segundos]] | `validado` | `+0.85` | `95%` | 2 |
| [[Historias_STARR]] | `validado` | `+0.85` | `95%` | 2 |
| [[InHire_Ordenacao_IA]] | `validado` | `+0.85` | `92%` | 2 |
| [[Stack_Nitida_E_Deploy]] | `validado` | `+0.85` | `92%` | 3 |

---

## 🔷 Evidências & Fontes Primárias (6)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Evidencia_Campanha_120_Candidaturas]] | `verificada` | `+1.00` | `98%` | 5 |
| [[Evidencia_Ashby_Funil_Volume]] | `verificada` | `+0.98` | `98%` | 4 |
| [[Evidencia_Greenhouse_ATS]] | `verificada` | `+0.95` | `98%` | 3 |
| [[Evidencia_USENIX_Prompt_Injection]] | `verificada` | `+0.95` | `100%` | 2 |
| [[Evidencia_InHire_Cielo]] | `verificada` | `+0.90` | `92%` | 2 |
| [[Evidencia_LearningCollider_30s]] | `verificada` | `+0.90` | `95%` | 3 |

---

## 🟠 Decisões & Regras Ativas (6)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Proibir_Agregadores_Jobgether]] | `aceita` | `+1.00` | `98%` | 3 |
| [[Vaga_Excepcional_LEVTY]] | `ativa` | `+1.00` | `100%` | 5 |
| [[Protocolo_Salarial_Blindado]] | `aceita` | `+0.95` | `97%` | 3 |
| [[Priorizar_Vagas_Recentes_25h]] | `aceita` | `+0.90` | `95%` | 3 |
| [[Regra_80_20_Senioridade]] | `aceita` | `+0.90` | `96%` | 3 |
| [[Abordagem_InMail_Cirurgica]] | `aceita` | `+0.85` | `90%` | 2 |

---

## 🔴 Restrições & Neurônios de Veto (5)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Prompt_Injection_CV]] | `ativa` | `-1.00` | `100%` | 3 |
| [[Zero_Match_Stack]] | `ativa` | `-1.00` | `99%` | 2 |
| [[Disparo_Massa_Cego]] | `ativa` | `-0.95` | `97%` | 2 |
| [[Bug_Mascara_Monetaria]] | `ativa` | `-0.90` | `99%` | 2 |
| [[Inflacao_Titulos_Escopo]] | `ativa` | `-0.90` | `95%` | 2 |

---

## 🩷 Feedbacks & Retroalimentação (2)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Feedback_Agregadores_Zero_Retorno]] | `registrado` | `-0.80` | `98%` | 4 |
| [[Feedback_LEVTY_Confirmacao_Ativa]] | `registrado` | `+0.70` | `100%` | 6 |

---

## ⚪ Simulações de Vagas Avaliadas (2)
| Nó | Status | Peso | Confiança | Conexões |
|---|---|---:|---:|---:|
| [[Sim_20261218_Jobgether_Backend_Senior]] | `vetada` | `-1.00` | `90%` | 8 |
| [[Sim_20261218_LEVTY_Trainee_Tech_2027]] | `aprovada` | `+0.97` | `90%` | 8 |

---

## ⚡ Como Executar o Motor Decisório (`zaedro_brain.py`)
```powershell
# Atualizar este dashboard, as comunidades e o Canvas após criar/editar nós:
python 06_Motor_Decisao/zaedro_brain.py sync-dashboard

# Avaliar uma vaga, salvar a simulação (propensity + feature_vector) e gerar o Canvas focal explicado:
python 06_Motor_Decisao/zaedro_brain.py evaluate-job --company "LEVTY" --title "Dev Trainee" --match 92 --seniority trainee --hours 12 --local-uberlandia --projects "Projeto_Aura_Clinic,Projeto_AgroTracer" --explain-graph

# Registrar feedback real (log-feedback), recalibrar pesos e gravar o exemplo rotulado da simulação:
python 06_Motor_Decisao/zaedro_brain.py log-feedback --company "LEVTY" --title "Trainee Tech 2027" --outcome entrevista --reason "Convite para etapa técnica presencial" --neurons "Timing_Primeiras_24h,Stack_Nitida_E_Deploy,Projeto_AgroTracer" --simulation "Sim_20261218_LEVTY_Trainee_Tech_2027"

# Higiene: recalcular Relações Tipadas e validar o YAML plano de todo o cofre:
python 06_Motor_Decisao/zaedro_brain.py migrate-vault
```
