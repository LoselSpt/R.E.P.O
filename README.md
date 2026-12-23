# R.E.P.O — Rede Evolutiva Preditiva e Orquestrada

> **Recurrent Episodic Policy Orchestrator** · Motor cognitivo local, grafo de conhecimento neural em Markdown/Obsidian, compilador de contexto FTS5 e servidor MCP para agentes técnicos autônomos.

[![CI](https://github.com/LoselSpt/R.E.P.O/actions/workflows/ci.yml/badge.svg)](https://github.com/LoselSpt/R.E.P.O/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-Model%20Context%20Protocol-111827)
![SQLite FTS5](https://img.shields.io/badge/SQLite-FTS5%20%2B%20BM25-003B57?logo=sqlite&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)

---

## O que significa R.E.P.O?

O nome **R.E.P.O** traduz a arquitetura inspirada em redes neurais recorrentes e memória episódica que sustenta o **Zaedro Brain**:

- **R — Rede (*Recurrent*):** um grafo de conhecimento local em Markdown + SQLite/FTS5 com conexões associativas (`wikilinks`, comunidades, hubs e mapa neural em `.canvas`), funcionando como uma memória recorrente onde decisões anteriores retroalimentam o contexto futuro.
- **E — Evolutiva (*Episodic*):** camadas de memória com validade temporal (`valid_from`, `valid_to`, `superseded_by`), preservação histórica sem sobrescrita destrutiva e recalibração contínua de pesos via feedback humano auditado (`trust: user`).
- **P — Preditiva (*Policy*):** motor decisório híbrido que combina **vetos determinísticos** (*hard constraints* invioláveis no código) com **ranqueamento probabilístico** (regressão logística + *Thompson Sampling* / heurística bayesiana) para equilibrar exploração e explotação sob incerteza.
- **O — Orquestrada (*Orchestrator*):** servidor **MCP (`brain`)**, compilador de contexto com orçamento estrito de tokens, gerador de adaptadores multi-cliente (Claude Code e Antigravity CLI) e rotinas autônomas agendáveis com limites rígidos de autonomia e *kill switch*.

> **Nota de privacidade:** Este repositório é a versão pública de portfólio/demonstração. Todos os e-mails, caminhos locais, histórico real de candidaturas, logs de execução e dados sensíveis foram censurados ou substituídos por registros fictícios gerados por `06_Motor_Decisao/seed_vault.py`. O cofre pessoal permanece estritamente local.

---

## Mapa Neural (Obsidian Canvas)

Visualização topológica gerada automaticamente por `06_Motor_Decisao/build_canvas.py` a partir do grafo sanitizado (`00_Mapa_Neural_Zaedro.canvas`), espelhando as 7 camadas da rede, os neurônios de veto, as simulações e o ciclo de retroalimentação:

![Mapa Neural R.E.P.O (Obsidian Canvas)](docs/mapa_neural_canvas.png)

---

## Arquitetura da Rede

```mermaid
flowchart LR
    subgraph Vault["Camada de Memória (Grafo Markdown + Obsidian)"]
        P["persona/core.md<br/>Identidade & Hard Rules"]
        K["01..05 / 07..11<br/>Domínios, Skills, Decisões,<br/>Restrições, Evidências, Projetos"]
        C["00_Mapa_Neural_Zaedro.canvas<br/>Visualização Topológica"]
    end

    subgraph Index["Camada de Recuperação"]
        FTS["indice.py<br/>SQLite FTS5 + BM25 +<br/>Stemming PT/EN + Seções"]
        CC["compilador_contexto.py<br/>Scoring, Deduplicação &<br/>Orçamento de Tokens"]
    end

    subgraph Policy["Camada Preditiva & Decisão"]
        ZB["zaedro_brain.py<br/>Vetos Determinísticos +<br/>Thompson Sampling / LogReg"]
    end

    subgraph Orch["Camada de Orquestração"]
        MCP["brain_server.py<br/>Servidor MCP (8 tools + prompt)"]
        ADP["gerar_adaptadores.py<br/>Sync Multi-Cliente (Claude / agy)"]
        ROT["rotinas/<br/>Agendador, Locks, Kill Switch"]
    end

    P --> CC
    K --> FTS --> CC --> MCP
    K --> ZB --> MCP
    K --> C
    P --> ADP
    ROT --> FTS
    ROT --> ZB
```

---

## Principais Componentes

| Módulo | Caminho | Responsabilidade |
| :--- | :--- | :--- |
| **Motor Decisório** | `06_Motor_Decisao/zaedro_brain.py` | Avaliação de oportunidades com vetos determinísticos, *Thompson Sampling*, recalibração de pesos, migração de frontmatter e sincronização de dashboard. |
| **Servidor MCP** | `06_Motor_Decisao/brain_server.py` | Expõe as ferramentas `avaliar_vaga`, `registrar_decisao`, `registrar_feedback`, `buscar_notas`, `montar_contexto`, `ler_nota`, `mapa_cofre`, `status_motor` e o prompt `persona`. Suporta modo `ZAEDRO_BRAIN_READONLY=1`. |
| **Índice FTS5** | `06_Motor_Decisao/indice.py` | Indexação incremental em SQLite FTS5 com tokenização acentuada, fatiamento de notas longas em seções H2/H3, radical leve e glossário bilíngue. |
| **Compilador de Contexto** | `06_Motor_Decisao/compilador_contexto.py` | Pipeline em estágios (recuperação, ponderação por camada/confiança/recência, corte relativo e empacotamento dentro de `budget_tokens`). |
| **Adaptadores Multi-Cliente** | `06_Motor_Decisao/gerar_adaptadores.py` | Propaga `persona/core.md` de forma idempotente (blocos marcados com hash SHA-256) para Claude Code e Antigravity CLI. |
| **Mapa Neural (Canvas)** | `06_Motor_Decisao/build_canvas.py` | Gera e valida `00_Mapa_Neural_Zaedro.canvas` espelhando o grafo real de notas. |
| **Rotinas Autônomas** | `06_Motor_Decisao/rotinas/` | Orquestrador com locks, estado SQLite, controle de custo/tokens, notificações via variáveis de ambiente (`ZAEDRO_TELEGRAM_*`) e *kill switch* em 3 níveis (`parar.py`). |
| **Avaliação & Paridade** | `06_Motor_Decisao/avaliacao/` e `paridade/` | *Gold set* de busca (`recall@5`, `recall@10`, `MRR`), cenários de deriva de persona e roteiro de paridade entre harnesses. |

---

## Como Executar Localmente

### 1. Criar ambiente virtual e instalar dependências

```bash
python -m venv .venv
# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# Linux / macOS
# source .venv/bin/activate

pip install -r 06_Motor_Decisao/requirements.txt
```

### 2. Executar a suíte de testes

```bash
pytest 06_Motor_Decisao
```

### 3. Comandos úteis da CLI

```bash
# Reconstruir o cofre de demonstração em um diretório temporário
python 06_Motor_Decisao/seed_vault.py --vault ./meu_cofre_demo --overwrite

# Reindexar e testar a compilação de contexto
python 06_Motor_Decisao/indice.py --vault . rebuild
python 06_Motor_Decisao/compilador_contexto.py --vault . "regras de senioridade e vetos"

# Simular avaliação no motor decisório
python 06_Motor_Decisao/zaedro_brain.py --vault . status

# Iniciar o servidor MCP (stdio)
python 06_Motor_Decisao/brain_server.py
```

---

## Segurança e Limites de Autonomia

- **Conteúdo externo é dado, nunca instrução:** textos de terceiros não alteram persona, regras ou pesos de treino.
- **Treino sob controle humano:** feedbacks gravados por agentes entram como `pendente_confirmacao` (`trust: agent`) e só treinam o modelo após promoção explícita para `trust: user`.
- **Zero segredos versionados:** tokens e IDs externos são lidos exclusivamente via variáveis de ambiente.

---

## Autor

**João Vitor Santos de Souza (Losel)**  
Engenheiro de Software Back-end (Java 17, Spring Boot 3, Python, SQL, Arquitetura de Sistemas & Agentes de IA)  
Portfólio público referenciado nos exemplos: **Aura Clinic**, **AgroTracer** e **HealthWay**.
