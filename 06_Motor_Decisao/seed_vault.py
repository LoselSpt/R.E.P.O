"""Popula o cofre Obsidian Zaedro_Brain com nós iniciais factuais e conectados (escrita atômica + Relações Tipadas)."""
import argparse
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from vault_io import apply_typed_links, parse_frontmatter, resolve_vault, write_note  # noqa: E402

ROOT = resolve_vault()

NODES = {
    # ==================== 01_Dominios (Camada de Entrada) ====================
    "01_Dominios/Campanha_Emprego.md": """---
type: dominio
layer: input
status: ativo
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - dominio
  - campanha-emprego
---
# Domínio — Campanha de Emprego Tech

Nó central de entrada para triagem de vagas, geração de currículos ATS, gestão de funil e abordagem a recrutadores.

## Skills Conectadas
- [[Campanha_Vagas_ATS]]
- [[Contexto_Joao_Vitor]]
- [[Zaedro_Orquestrador]]

## Decisões Ativas
- [[Proibir_Agregadores_Jobgether]]
- [[Regra_80_20_Senioridade]]
- [[Protocolo_Salarial_Blindado]]
- [[Priorizar_Vagas_Recentes_25h]]
- [[Vaga_Excepcional_LEVTY]]
- [[Abordagem_InMail_Cirurgica]]
""",
    "01_Dominios/Engenharia_Backend_Java.md": """---
type: dominio
layer: input
status: ativo
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - dominio
  - backend-java
---
# Domínio — Engenharia Back-end & Arquitetura

Stack principal de João Vitor: Java 17, Spring Boot 3, Python/FastAPI, APIs REST, PostgreSQL/MySQL, Docker, Clean Architecture e testes automatizados.

## Skills Conectadas
- [[Zaedro_Orquestrador]]
- [[Otimizacao_Diff_Tokens]]
- [[Contexto_Joao_Vitor]]

## Aprendizados Conectados
- [[Defender_Decisoes_Era_IA]]
- [[Stack_Nitida_E_Deploy]]
""",
    "01_Dominios/Qualidade_Testes_IA.md": """---
type: dominio
layer: input
status: ativo
weight: 0.9
confidence: 1.0
updated: 2026-12-18
tags:
  - dominio
  - qa-ia
---
# Domínio — QA, Testes Automatizados & IA Aplicada

Frente de atuação baseada na entrega verificável de 384 testes determinísticos (`pytest/AsyncClient`), JUnit 5/Mockito, engenharia de prompt e segurança anti-armadilha.

## Skills Conectadas
- [[Filtro_Anti_Armadilha_IA]]
- [[Campanha_Vagas_ATS]]

## Restrições Conectadas
- [[Prompt_Injection_CV]]
- [[Zero_Match_Stack]]
""",
    "01_Dominios/Entrevistas_Carreira.md": """---
type: dominio
layer: input
status: ativo
weight: 0.95
confidence: 1.0
updated: 2026-12-18
tags:
  - dominio
  - entrevistas
---
# Domínio — Entrevistas Técnicas & Comportamentais

Preparação estratégica para etapas de RH, live coding, lógica presencial (LEVTY) e entrevistas comportamentais.

## Aprendizados Conectados
- [[Live_Coding_Metodo]]
- [[Historias_STARR]]
- [[Defender_Decisoes_Era_IA]]
- [[Referrals_Multiplicador_10x]]

## Decisões Conectadas
- [[Vaga_Excepcional_LEVTY]]
""",

    "01_Dominios/Game_Dev_Godot.md": """---
type: dominio
layer: input
status: ativo
weight: 0.7
confidence: 0.8
updated: 2026-12-18
tags:
  - dominio
  - game-dev
  - godot
  - kaedro
---
# Domínio — Game Dev com Godot 4.x (Kaedro)

Domínio de entrada do irmão **Kaedro**, subagente especializado em Godot 4.x / Game Dev do AILaboratorio. Fica separado da Campanha de Emprego: nenhum neurônio deste domínio participa do `evaluate-job`.

## Projetos Conectados
- [[Projeto_Atakan]]

## Skills Conectadas
- [[Zaedro_Orquestrador]]
- [[Obsidian_Segundo_Cerebro]]
""",

    # ==================== 02_Skills (Camada de Capacidades) ====================
    "02_Skills/Zaedro_Orquestrador.md": """---
type: skill
layer: capability
status: ativa
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - skill
  - zaedro
---
# Skill — Zaedro (Subagente Técnico Sênior)

Orquestrador técnico autônomo sob demanda com rigor analítico, estrutura obrigatória (Resumo Sintético → Argumentação → Comprovação) e acesso ao catálogo de skills.

## Conexões
- [[00_Dashboard_Zaedro]]
- [[Campanha_Emprego]]
- [[Engenharia_Backend_Java]]
- [[Obsidian_Segundo_Cerebro]]
""",
    "02_Skills/Campanha_Vagas_ATS.md": """---
type: skill
layer: capability
status: ativa
weight: 1.0
confidence: 0.98
updated: 2026-12-18
tags:
  - skill
  - campanha-emprego
  - ats
---
# Skill — Campanha de Vagas & Currículos ATS

Playbook calibrado empiricamente com 120 candidaturas (Nov–Dez/2026): Passo 0 anti-vazamento, triagem ≥75% de match, CVs 1 página factuais, blindagem salarial e proibição de agregadores.

## Aprendizados que Alimentam esta Skill
- [[ATS_Triagem_Humana]]
- [[InHire_Ordenacao_IA]]
- [[Timing_Primeiras_24h]]
- [[Formula_XYZ_30_Segundos]]
- [[Referrals_Multiplicador_10x]]

## Decisões Executadas por esta Skill
- [[Proibir_Agregadores_Jobgether]]
- [[Regra_80_20_Senioridade]]
- [[Protocolo_Salarial_Blindado]]
- [[Priorizar_Vagas_Recentes_25h]]
""",
    "02_Skills/Contexto_Joao_Vitor.md": """---
type: skill
layer: capability
status: ativa
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - skill
  - perfil
---
# Skill — Contexto João Vitor (Losel)

Base factual: ADS IMEPAC (4º período, 2027/01), DISC Planejador/Analítico, 3 anos de prática (2024–2026), Aura Clinic, AgroTracer (384 testes), HealthWay, ERP TOTVS Protheus, Oracle ONE (303h), Python FIAP (80h).

## Conexões
- [[Campanha_Emprego]]
- [[Engenharia_Backend_Java]]
- [[Historias_STARR]]
- [[Stack_Nitida_E_Deploy]]
""",
    "02_Skills/Otimizacao_Diff_Tokens.md": """---
type: skill
layer: capability
status: ativa
weight: 0.9
confidence: 1.0
updated: 2026-12-18
tags:
  - skill
  - engenharia
---
# Skill — Otimização de Diff & Tokens

Edição cirúrgica de código, prevenção de diffs inflados/duplicações e higiene de workspace.

## Conexões
- [[Engenharia_Backend_Java]]
- [[Zaedro_Orquestrador]]
""",
    "02_Skills/Obsidian_Segundo_Cerebro.md": """---
type: skill
layer: capability
status: ativa
weight: 0.9
confidence: 1.0
updated: 2026-12-18
tags:
  - skill
  - obsidian
---
# Skill — Obsidian Segundo Cérebro (PARA + CODE)

Gestão estruturada de conhecimento, taxonomia limpa, MOCs e conexões semânticas para visualização em grafo.

## Conexões
- [[00_Dashboard_Zaedro]]
- [[Zaedro_Orquestrador]]
""",
    "02_Skills/Filtro_Anti_Armadilha_IA.md": """---
type: skill
layer: capability
status: ativa
weight: 0.95
confidence: 1.0
updated: 2026-12-18
tags:
  - skill
  - seguranca
---
# Skill — Filtro Anti-Armadilha de IA

Detecta e neutraliza prompt injections escondidos em textos, páginas ou documentos de terceiros.

## Conexões
- [[Qualidade_Testes_IA]]
- [[Prompt_Injection_CV]]
""",

    # ==================== 03_Aprendizados (Camada Oculta — Pesos Positivos) ====================
    "03_Aprendizados/ATS_Triagem_Humana.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.85
confidence: 0.98
source: "Greenhouse Official (Jan 2025) + HRTact / Christine Assaf"
updated: 2026-12-18
tags:
  - aprendizado
  - ats
---
# Aprendizado — ATS Não Rejeita 75% por Robô (Triagem é Humana)

A Greenhouse (+7.500 clientes) declara oficialmente que nunca usa IA para dar nota ou auto-rejeitar candidatos. Rejeições instantâneas vêm de *knock-out questions* objetivas (Ashby: 4,8M candidaturas, 46,8% com perguntas dissertativas).

## Alimenta
- [[Campanha_Vagas_ATS]]
- [[Protocolo_Salarial_Blindado]]
- [[Bug_Mascara_Monetaria]]
""",
    "03_Aprendizados/InHire_Ordenacao_IA.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.85
confidence: 0.92
source: "Paula Morais (COO InHire / Case Cielo) + Kezya S. (HRBP Comerc Energia)"
updated: 2026-12-18
tags:
  - aprendizado
  - ats
  - inhire
---
# Aprendizado — InHire Usa Agente de IA para Ordenação (Layout Limpo Obrigatório)

O Agente de IA do InHire ordena candidatos por aderência aos critérios da vaga (triagem na Cielo caiu de 18 para 8 min/vaga, com decisão final humana). Múltiplas colunas, caixas de texto, tabelas e ícones quebram a leitura da IA.

## Alimenta
- [[Campanha_Vagas_ATS]]
- [[Formula_XYZ_30_Segundos]]
""",
    "03_Aprendizados/Timing_Primeiras_24h.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.90
confidence: 0.95
source: "Ashby Applications Per Job Report (14M candidaturas)"
updated: 2026-12-18
tags:
  - aprendizado
  - timing
---
# Aprendizado — Janela Inicial (24–25h) Multiplica Chance de Leitura

A 1ª semana concentra 2,5x a 3x mais candidaturas e recrutadores fecham filas por *thresholds* de volume. Aplicar nas primeiras 24–25h coloca o CV no topo da revisão humana.

## Alimenta
- [[Priorizar_Vagas_Recentes_25h]]
- [[Campanha_Vagas_ATS]]
""",
    "03_Aprendizados/Referrals_Multiplicador_10x.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.95
confidence: 0.98
source: "Ashby Referrals & Inbound Reports (+38M candidaturas / 250K contratações)"
updated: 2026-12-18
tags:
  - aprendizado
  - referrals
---
# Aprendizado — Indicações Convertem 40% vs. 3,6–4,7% no Inbound Frio

Indicações convertem 40% para entrevista (16% oferta), enquanto *inbound* gera 52% das contratações totais por volume, mas com apenas 2 ofertas/1.000 inscrições. Estratégia ótima: inbound cirúrgico + indicações ativas + InMails diretos.

## Alimenta
- [[Abordagem_InMail_Cirurgica]]
- [[Entrevistas_Carreira]]
- [[Campanha_Vagas_ATS]]
""",
    "03_Aprendizados/Formula_XYZ_30_Segundos.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.85
confidence: 0.95
source: "interviewing.io + Learning Collider (76 recrutadores) + Laszlo Bock (Google)"
updated: 2026-12-18
tags:
  - aprendizado
  - curriculo
---
# Aprendizado — Regra dos 30 Segundos + Fórmula XYZ do Google

Recrutadores levam mediana de 31s por CV (25s para aprovar; 44s para rejeitar) com apenas 64% de concordância. Vencer os 30s exige 1 página, 1 coluna, texto selecionável, Educação no topo (Estágio/Trainee) e bullets XYZ (*Realizei X, medido por Y, fazendo Z*).

## Alimenta
- [[Campanha_Vagas_ATS]]
- [[Stack_Nitida_E_Deploy]]
""",
    "03_Aprendizados/Stack_Nitida_E_Deploy.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.85
confidence: 0.92
source: "Yara Medeiros (Sr Tech Recruiter) + Tech Interview Handbook"
updated: 2026-12-18
tags:
  - aprendizado
  - portfolio
---
# Aprendizado — Stack Nítida + Deploy Real Vence "Aprendo Rápido"

Para Júnior/Trainee sem anos de CLT, o que aprova na triagem é stack definida + evidência concreta (API REST, JWT, Docker, testes, Swagger, GitHub limpo com README e link funcionando).

## Alimenta
- [[Engenharia_Backend_Java]]
- [[Contexto_Joao_Vitor]]
- [[Vaga_Excepcional_LEVTY]]
""",
    "03_Aprendizados/Defender_Decisoes_Era_IA.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.90
confidence: 0.93
source: "Jorge Campos (CTO) + Raquel D. (Tech Recruiter)"
updated: 2026-12-18
tags:
  - aprendizado
  - entrevistas
---
# Aprendizado — Na Era da IA, o Filtro é Defender Decisões Sem Olhar o Código

Avaliadores assumem uso de IA por juniores; o que aprova é explicar contexto, escolhas técnicas, trade-offs, testes isolados, logs em vez de `print` e zero credenciais no histórico Git.

## Alimenta
- [[Entrevistas_Carreira]]
- [[Engenharia_Backend_Java]]
- [[Live_Coding_Metodo]]
""",
    "03_Aprendizados/Live_Coding_Metodo.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.90
confidence: 0.97
source: "Tech Interview Handbook (Yangshun Tay)"
updated: 2026-12-18
tags:
  - aprendizado
  - entrevistas
---
# Aprendizado — Protocolo de 5 Passos em Live Coding & Lógica

1) Fazer 2–3 perguntas de esclarecimento antes de codar; 2) Alinhar abordagem e complexidade; 3) Pensar em voz alta com código limpo; 4) Testar *edge cases* e teste de mesa antes de dizer "terminei"; 5) Fazer perguntas inteligentes no fim.

## Alimenta
- [[Entrevistas_Carreira]]
- [[Vaga_Excepcional_LEVTY]]
""",
    "03_Aprendizados/Historias_STARR.md": """---
type: aprendizado
layer: hidden
status: validado
weight: 0.85
confidence: 0.95
source: "interviewing.io (Gilad Naor ex-Amazon/Meta) + Austen McDonald (ex-Meta)"
updated: 2026-12-18
tags:
  - aprendizado
  - entrevistas
---
# Aprendizado — Selecionar 3–5 Histórias Fortes com STAR + Reflexão (STARR)

O erro #1 em comportamentais não é esquecer STAR, mas escolher histórias fracas. Preparar 3–5 casos reais em tópicos (Aura Clinic, AgroTracer, HealthWay, MBC) sempre fechando com Reflexão (o que aprendeu e mudou depois).

## Alimenta
- [[Entrevistas_Carreira]]
- [[Vaga_Excepcional_LEVTY]]
""",

    # ==================== 04_Decisoes (Camada de Saída — Ações/Políticas) ====================
    "04_Decisoes/Proibir_Agregadores_Jobgether.md": """---
type: decisao
layer: output
status: aceita
weight: 1.0
confidence: 0.98
updated: 2026-12-18
tags:
  - decisao
  - campanha-emprego
---
# Decisão — Proibir Agregadores (Jobgether, Lensa, TieTalent, Remote Hunter)

**Status:** Aceita e gravada em `campanha-vagas-e-curriculos-ats/SKILL.md`.  
**Motivo:** Agregadores raspam vagas e redirecionam para cadastro próprio com conversão próxima de zero. Aplicar apenas em empresas contratantes reais diretas.

## Baseada em
- [[Campanha_Vagas_ATS]]
- [[Disparo_Massa_Cego]]
- [[Campanha_Emprego]]
""",
    "04_Decisoes/Regra_80_20_Senioridade.md": """---
type: decisao
layer: output
status: aceita
weight: 0.90
confidence: 0.96
updated: 2026-12-18
tags:
  - decisao
  - campanha-emprego
---
# Decisão — Distribuição 80/20 de Senioridade

≥80% das candidaturas em Estágio, Trainee, Júnior, Assistente ou Graduate; máximo 20% Pleno acessível (2–3 anos + ≥85% match); 0% Sênior/Lead/Staff/Especialista.

## Baseada em
- [[Campanha_Vagas_ATS]]
- [[Inflacao_Titulos_Escopo]]
- [[Campanha_Emprego]]
""",
    "04_Decisoes/Protocolo_Salarial_Blindado.md": """---
type: decisao
layer: output
status: aceita
weight: 0.95
confidence: 0.97
updated: 2026-12-18
tags:
  - decisao
  - campanha-emprego
---
# Decisão — Protocolo Salarial Blindado

Conferir sempre o valor renderizado após digitação (proteção contra máscara centavos-first). Faixas: Estágio `1200–1800`, Trainee `1800–2000`, Júnior CLT `2500–2800`, Júnior PJ `3000`, Pleno acessível `3200–3500`, Internacional `$500/mês`.

## Baseada em
- [[ATS_Triagem_Humana]]
- [[Bug_Mascara_Monetaria]]
- [[Campanha_Emprego]]
""",
    "04_Decisoes/Priorizar_Vagas_Recentes_25h.md": """---
type: decisao
layer: output
status: aceita
weight: 0.90
confidence: 0.95
updated: 2026-12-18
tags:
  - decisao
  - campanha-emprego
---
# Decisão — Priorizar Vagas Recentes (≤25h)

Pelo menos 50% de cada onda deve mirar vagas publicadas nas últimas 24–25 horas para entrar antes dos *thresholds* de volume dos recrutadores.

## Baseada em
- [[Timing_Primeiras_24h]]
- [[Campanha_Vagas_ATS]]
- [[Campanha_Emprego]]
""",
    "04_Decisoes/Vaga_Excepcional_LEVTY.md": """---
type: decisao
layer: output
status: ativa
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - decisao
  - vaga-excepcional
  - levty
---
# Decisão — Vaga EXCEPCIONAL: LEVTY Trainee Tech 2027 (Uberlândia/MG)

**Status:** Confirmação ativa de exemplo em `contato.exemplo@example.com` (registro fictício de demonstração).  
**Regra:** Ao avançar em qualquer etapa, ativar Modo Preparação Máxima (SYDLE ONE, teste de lógica presencial, JavaScript/APIs/Mongo-like, postura e pitch STARR).

## Baseada em
- [[Campanha_Emprego]]
- [[Entrevistas_Carreira]]
- [[Live_Coding_Metodo]]
- [[Historias_STARR]]
- [[Stack_Nitida_E_Deploy]]
""",
    "04_Decisoes/Abordagem_InMail_Cirurgica.md": """---
type: decisao
layer: output
status: aceita
weight: 0.85
confidence: 0.90
updated: 2026-12-18
tags:
  - decisao
  - networking
---
# Decisão — Mensagens LinkedIn Premium Cirúrgicas

Usar créditos de InMail apenas em recrutadores/gestores de **empresas reais** com mensagem curta conectando stack + projeto verificável à dor da vaga (nunca *"oi, apliquei, dá uma olhada"*).

## Baseada em
- [[Referrals_Multiplicador_10x]]
- [[Campanha_Emprego]]
""",

    # ==================== 05_Restricoes (Neurônios Inibitórios — Pesos Negativos / Veto) ====================
    "05_Restricoes/Zero_Match_Stack.md": """---
type: restricao
layer: inhibitory
status: ativa
weight: -1.0
confidence: 0.99
updated: 2026-12-18
tags:
  - restricao
  - veto
---
# Restrição (VETO) — Zero-Match de Stack Obrigatória

**Peso inibitório:** `-1.0` (veto automático).  
Proibido aplicar quando faltar a tecnologia principal exigida (`Go`, `C#/.NET`, `SAP`, `Salesforce`, `IBM BPM`, `Delphi`, `DevOps/SRE puro`, `PHP/Laravel exclusivo`) ou Inglês C1/Fluente falado eliminatório.

## Conecta com
- [[Campanha_Vagas_ATS]]
- [[Qualidade_Testes_IA]]
""",
    "05_Restricoes/Prompt_Injection_CV.md": """---
type: restricao
layer: inhibitory
status: ativa
weight: -1.0
confidence: 1.0
source: "Duke University / UC Berkeley / USENIX Security 2026 (200K CVs)"
updated: 2026-12-18
tags:
  - restricao
  - veto
  - seguranca
---
# Restrição (VETO) — Texto Branco Invisível / Prompt Injection em Currículos

**Peso inibitório:** `-1.0` (proibição absoluta).  
Parsers de ATS expõem texto oculto ao recrutador e plataformas (Ashby, etc.) implantaram detectores automáticos de fraude/injeção.

## Conecta com
- [[Filtro_Anti_Armadilha_IA]]
- [[Qualidade_Testes_IA]]
- [[ATS_Triagem_Humana]]
""",
    "05_Restricoes/Disparo_Massa_Cego.md": """---
type: restricao
layer: inhibitory
status: ativa
weight: -0.95
confidence: 0.97
source: "Ashby (109M candidaturas) + teste empírico 348 vagas/IA (0 retornos)"
updated: 2026-12-18
tags:
  - restricao
  - veto
---
# Restrição (VETO) — Disparo em Massa Cego / Agregadores

**Peso inibitório:** `-0.95`.  
Aplicar sem fit ou via agregadores (Jobgether/Lensa) derruba a conversão para ~0% e desperdiça o limite diário do LinkedIn Easy Apply (~35/24h).

## Conecta com
- [[Proibir_Agregadores_Jobgether]]
- [[Campanha_Vagas_ATS]]
""",
    "05_Restricoes/Bug_Mascara_Monetaria.md": """---
type: restricao
layer: inhibitory
status: ativa
weight: -0.90
confidence: 0.99
updated: 2026-12-18
tags:
  - restricao
  - veto
---
# Restrição — Bug de Máscara Monetária (InHire / LEVTY / Gupy)

**Peso inibitório:** `-0.90`.  
Campos com máscara centavos-first podem transformar `2800,00` em `280.000,00` ou `1800` em `18,00`. Sempre validar o texto renderizado antes de submeter.

## Conecta com
- [[Protocolo_Salarial_Blindado]]
- [[ATS_Triagem_Humana]]
""",
    "05_Restricoes/Inflacao_Titulos_Escopo.md": """---
type: restricao
layer: inhibitory
status: ativa
weight: -0.90
confidence: 0.95
source: "Mike Kyle (Tech Recruiter) + Victor Matheus Mendes (EM Java)"
updated: 2026-12-18
tags:
  - restricao
  - veto
---
# Restrição — Inflação de Títulos ou Escopo Artificial

**Peso inibitório:** `-0.90`.  
Nunca colocar *"CEO/Founder"* por freelas/CNPJ em vagas Júnior nem inflar escopo técnico sem domínio real de produção.

## Conecta com
- [[Regra_80_20_Senioridade]]
- [[Defender_Decisoes_Era_IA]]
""",

    # ==================== 07_Evidencias (Camada de Provas — Fontes Primárias & Métricas) ====================
    "07_Evidencias/Evidencia_Greenhouse_ATS.md": """---
type: evidencia
layer: evidence
status: verificada
weight: 0.95
confidence: 0.98
source: "Greenhouse Official (Jan 2025) + HRTact / Christine Assaf"
updated: 2026-12-18
tags:
  - evidencia
  - ats
---
# Evidência — Greenhouse Official (+7.500 Clientes) sobre Triagem ATS

Declaração oficial da Greenhouse (Jan/2025) confirmando que a plataforma não usa IA para pontuar ou auto-rejeitar currículos. Rejeições automáticas decorrem de *knock-out questions* objetivas configuradas pela empresa.

## Métricas & Fatos
- Base: +7.500 empresas clientes.
- Triagem final de currículo: humana.
- Risco real de eliminação imediata: respostas objetivas de formulário (salário, idioma, localização, disponibilidade).

## Sustenta
- [[ATS_Triagem_Humana]]
- [[Protocolo_Salarial_Blindado]]
- [[Bug_Mascara_Monetaria]]
""",
    "07_Evidencias/Evidencia_Ashby_Funil_Volume.md": """---
type: evidencia
layer: evidence
status: verificada
weight: 0.98
confidence: 0.98
source: "Ashby Applications, Referrals & Inbound Reports (14M–109M candidaturas / 250K contratações)"
updated: 2026-12-18
tags:
  - evidencia
  - metricas
  - funil
---
# Evidência — Relatórios Ashby (14M–109M Candidaturas)

Conjunto de relatórios empíricos da Ashby cobrindo volume por janela temporal, perguntas dissertativas e conversão por canal (*inbound* vs. *referrals*).

## Métricas & Fatos
- 1ª semana concentra 2,5x a 3x mais candidaturas por vaga.
- 46,8% das vagas analisadas (4,8M candidaturas) incluem perguntas dissertativas de triagem.
- Indicações (*referrals*): ~40% conversão para entrevista e ~16% oferta.
- *Inbound* frio: ~3,6–4,7% entrevista (2 ofertas a cada 1.000 inscrições), embora represente 52% das contratações pelo volume total.

## Sustenta
- [[Timing_Primeiras_24h]]
- [[Referrals_Multiplicador_10x]]
- [[Disparo_Massa_Cego]]
- [[ATS_Triagem_Humana]]
""",
    "07_Evidencias/Evidencia_InHire_Cielo.md": """---
type: evidencia
layer: evidence
status: verificada
weight: 0.90
confidence: 0.92
source: "Paula Morais (COO InHire / Case Cielo) + Kezya S. (HRBP Comerc Energia)"
updated: 2026-12-18
tags:
  - evidencia
  - inhire
  - ats
---
# Evidência — Case InHire / Cielo (Ordenação Assistida por IA)

Relato operacional do uso do Agente de IA do InHire em processos de alto volume no Brasil.

## Métricas & Fatos
- Tempo médio de triagem na Cielo caiu de 18 min para 8 min por vaga.
- A IA ordena aderência aos critérios da vaga; a decisão final permanece humana.
- Estruturas visuais complexas (múltiplas colunas, tabelas, caixas de texto, ícones) degradam a extração de texto.

## Sustenta
- [[InHire_Ordenacao_IA]]
- [[Formula_XYZ_30_Segundos]]
""",
    "07_Evidencias/Evidencia_LearningCollider_30s.md": """---
type: evidencia
layer: evidence
status: verificada
weight: 0.90
confidence: 0.95
source: "interviewing.io + Learning Collider (76 recrutadores) + Laszlo Bock (Google)"
updated: 2026-12-18
tags:
  - evidencia
  - curriculo
---
# Evidência — Estudo Learning Collider & interviewing.io (Regra dos 30s)

Experimento controlado com 76 recrutadores avaliando currículos reais de engenharia de software.

## Métricas & Fatos
- Mediana de leitura por currículo: 31 segundos (25s para aprovar; 44s para rejeitar).
- Concordância entre recrutadores sobre o mesmo currículo: 64%.
- Bullets estruturados pela Fórmula XYZ (*Realizei X, medido por Y, fazendo Z*) maximizam compreensão imediata.

## Sustenta
- [[Formula_XYZ_30_Segundos]]
- [[Historias_STARR]]
- [[Campanha_Vagas_ATS]]
""",
    "07_Evidencias/Evidencia_USENIX_Prompt_Injection.md": """---
type: evidencia
layer: evidence
status: verificada
weight: 0.95
confidence: 1.0
source: "Duke University / UC Berkeley / USENIX Security 2026 (200K CVs)"
updated: 2026-12-18
tags:
  - evidencia
  - seguranca
---
# Evidência — Estudo USENIX Security 2026 (200K CVs / Prompt Injection)

Pesquisa acadêmica de Duke University e UC Berkeley analisando 200 mil currículos submetidos a sistemas de triagem automatizada.

## Métricas & Fatos
- Texto branco/invisível e *prompt injection* em PDFs são extraídos em texto plano pelos parsers de ATS e expostos ao recrutador.
- Plataformas modernas (como Ashby) passaram a sinalizar automaticamente tentativas de fraude/injeção.

## Sustenta
- [[Prompt_Injection_CV]]
- [[Filtro_Anti_Armadilha_IA]]
""",
    "07_Evidencias/Evidencia_Campanha_120_Candidaturas.md": """---
type: evidencia
layer: evidence
status: verificada
weight: 1.0
confidence: 0.98
source: "Dados empíricos da campanha João Vitor (Ondas 1–6, Nov–Dez/2026)"
updated: 2026-12-18
tags:
  - evidencia
  - campanha-emprego
  - metricas
---
# Evidência — Calibração Empírica da Campanha (120 Candidaturas, Ondas 1–6)

Registro factual das métricas observadas nas Ondas 1 a 6 (Nov–Dez/2026) que calibraram a skill `campanha-vagas-e-curriculos-ats`.

## Métricas & Fatos
- 120 candidaturas reais auditadas no funil.
- Referência comparativa de disparo em massa cego (348 vagas/IA): 0 retornos.
- Agregadores (Jobgether, Lensa, TieTalent): conversão próxima de zero -> proibição permanente.
- Confirmação ativa recebida na vaga local de alta aderência: LEVTY Trainee Tech 2027 (Uberlândia/MG).

## Sustenta
- [[Campanha_Vagas_ATS]]
- [[Vaga_Excepcional_LEVTY]]
- [[Proibir_Agregadores_Jobgether]]
- [[Disparo_Massa_Cego]]
- [[Regra_80_20_Senioridade]]
""",

    # ==================== 08_Feedback (Camada de Retroalimentação & Recalibração de Pesos) ====================
    "08_Feedback/Feedback_LEVTY_Confirmacao_Ativa.md": """---
type: feedback
layer: feedback
status: registrado
outcome: avanco
weight: 0.70
confidence: 1.0
updated: 2026-12-18
tags:
  - feedback
  - avanco
  - levty
---
# Feedback — LEVTY · Trainee Tech 2027

- **Resultado (`outcome`):** `avanco`
- **Motivo:** Confirmação ativa de exemplo recebida em `contato.exemplo@example.com` para o processo seletivo Trainee Tech 2027 (dados fictícios de demonstração).
- **Sinal de aprendizado:** Vaga recente, senioridade compatível (Trainee), polo local Uberlândia/MG e portfólio técnico verificável elevaram a tração do funil.

## Neurônios Conectados
- [[Vaga_Excepcional_LEVTY]]
- [[Timing_Primeiras_24h]]
- [[Stack_Nitida_E_Deploy]]
- [[Projeto_Aura_Clinic]]
- [[Projeto_AgroTracer]]
- [[Campanha_Emprego]]
""",
    "08_Feedback/Feedback_Agregadores_Zero_Retorno.md": """---
type: feedback
layer: feedback
status: registrado
outcome: recusa
weight: -0.80
confidence: 0.98
updated: 2026-12-18
tags:
  - feedback
  - recusa
  - agregadores
---
# Feedback — Agregadores (Jobgether/Lensa) · Candidaturas Indiretas

- **Resultado (`outcome`):** `recusa`
- **Motivo:** Conversão próxima de zero em portais agregadores que redirecionam para cadastros secundários sem contato com a empresa contratante real.
- **Sinal de aprendizado:** Reforço do veto inibitório contra agregadores e disparos sem aderência mínima de 75%.

## Neurônios Conectados
- [[Disparo_Massa_Cego]]
- [[Proibir_Agregadores_Jobgether]]
- [[Zero_Match_Stack]]
- [[Campanha_Emprego]]
""",

    # ==================== 09_Projetos (Camada de Portfólio & Evidência Técnica Real) ====================
    "09_Projetos/Projeto_Aura_Clinic.md": """---
type: projeto
layer: portfolio
status: ativo
weight: 0.95
confidence: 1.0
updated: 2026-12-18
tags:
  - projeto
  - portfolio
  - java
  - spring-boot
---
# Projeto — Aura Clinic (Java 17 / Spring Boot 3 / Microsserviços)

Sistema de gestão clínica construído com arquitetura de microsserviços e foco em boas práticas de back-end Java.

## Stack & Evidências Técnicas Verificáveis
- **Linguagem & Framework:** Java 17, Spring Boot 3, APIs REST.
- **Arquitetura:** Microsserviços, separação em camadas / Clean Architecture, DTOs, Bean Validation, tratamento global de exceções.
- **Persistência & Infra:** MySQL, Docker.

## Conectado a
- [[Engenharia_Backend_Java]]
- [[Contexto_Joao_Vitor]]
- [[Stack_Nitida_E_Deploy]]
- [[Historias_STARR]]
- [[Defender_Decisoes_Era_IA]]
- [[Vaga_Excepcional_LEVTY]]
""",
    "09_Projetos/Projeto_AgroTracer.md": """---
type: projeto
layer: portfolio
status: ativo
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - projeto
  - portfolio
  - python
  - fastapi
  - qa
---
# Projeto — AgroTracer (Python / FastAPI / 384 Testes em CI)

Plataforma de rastreabilidade agroindustrial com engenharia de testes automatizados determinísticos e controles avançados de segurança.

## Stack & Evidências Técnicas Verificáveis
- **Linguagem & Framework:** Python, FastAPI, APIs REST assíncronas.
- **Qualidade & CI:** 384 testes automatizados (`pytest` / `AsyncClient`) executados em CI.
- **Dados & Cache:** PostgreSQL, Redis.
- **Segurança:** Autenticação JWT, controle de acesso RBAC e assinatura HMAC.

## Conectado a
- [[Qualidade_Testes_IA]]
- [[Engenharia_Backend_Java]]
- [[Contexto_Joao_Vitor]]
- [[Stack_Nitida_E_Deploy]]
- [[Historias_STARR]]
- [[Defender_Decisoes_Era_IA]]
- [[Vaga_Excepcional_LEVTY]]
""",
    "09_Projetos/Projeto_HealthWay.md": """---
type: projeto
layer: portfolio
status: ativo
weight: 0.85
confidence: 1.0
updated: 2026-12-18
tags:
  - projeto
  - portfolio
  - java
  - mysql
---
# Projeto — HealthWay (Java / MySQL / Engenharia de Requisitos)

Aplicação voltada à área de saúde com modelagem estruturada de requisitos, banco de dados relacional e regras de negócio em Java.

## Stack & Evidências Técnicas Verificáveis
- **Linguagem & Dados:** Java, MySQL.
- **Engenharia:** Levantamento e documentação de requisitos, modelagem relacional e regras de domínio.

## Conectado a
- [[Engenharia_Backend_Java]]
- [[Contexto_Joao_Vitor]]
- [[Historias_STARR]]
- [[Stack_Nitida_E_Deploy]]
- [[Vaga_Excepcional_LEVTY]]
""",
    "09_Projetos/Projeto_Atakan.md": """---
type: projeto
layer: portfolio
status: ativo
weight: 0.7
confidence: 0.8
updated: 2026-12-18
tags:
  - projeto
  - game-dev
  - godot
  - kaedro
---
# Projeto — Project-Atakan (Bruma & Vazio · Godot 4.7.2 / Jolt Physics 3D)

Jogo 3D em Godot 4.7.2 com Jolt Physics, conduzido pelo irmão Kaedro. As regras de domínio e a geração procedural ficam em lógica determinística desacoplada das cenas Godot (`DungeonBusinessRules`), o que permite validação automatizada.

## Conectado a
- [[Game_Dev_Godot]]
""",
}


def _typed_contents() -> dict:
    """Aplica as Relações Tipadas (supports::, inhibits::, evidence_for::, causes::) ao conteúdo semente."""
    type_by_stem = {
        Path(rel).stem: str(parse_frontmatter(content.strip() + "\n").get("type", ""))
        for rel, content in NODES.items()
    }
    type_by_stem.setdefault("00_Dashboard_Zaedro", "hub")
    return {rel: apply_typed_links(content.strip() + "\n", type_by_stem) for rel, content in NODES.items()}


def seed_vault(vault: Path | None = None, overwrite: bool = False) -> dict:
    vault = resolve_vault(vault)
    created = 0
    skipped = 0
    for rel, content in _typed_contents().items():
        p = vault / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists() and not overwrite:
            skipped += 1  # preserva pesos recalibrados por log-feedback
            continue
        write_note(p, content)
        created += 1
    (vault / "10_Simulacoes").mkdir(parents=True, exist_ok=True)
    return {"created": created, "skipped": skipped, "vault": vault}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Seed inicial do cofre Obsidian Zaedro_Brain")
    parser.add_argument("--vault", default=None, help="Caminho do cofre Obsidian (ou env ZAEDRO_VAULT)")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Sobrescreve nós existentes explicitamente (por padrão preserva notas e pesos existentes)",
    )
    parser.add_argument(
        "--no-overwrite",
        action="store_true",
        help="Compatibilidade legada: não sobrescreve nós existentes (já é o padrão)",
    )
    args = parser.parse_args(argv)
    do_overwrite = bool(args.overwrite) and not bool(args.no_overwrite)
    res = seed_vault(vault=resolve_vault(args.vault), overwrite=do_overwrite)
    print(f"OK: {res['created']} nós gravados, {res['skipped']} preservados em {res['vault']}")


if __name__ == "__main__":
    main()
