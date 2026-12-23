---
type: restricao
layer: inhibitory
status: ativa
weight: -0.90
confidence: 0.99
updated: 2026-12-18
tags:
  - restricao
  - veto
trust: verified
source: vault
valid_from: 2026-12-18
valid_to: ""
recorded_at: 2026-12-18
superseded_by: ""
derived: false
last_accessed: 2026-12-18
---
# Restrição — Bug de Máscara Monetária (InHire / LEVTY / Gupy)

**Peso inibitório:** `-0.90`.  
Campos com máscara centavos-first podem transformar `2800,00` em `280.000,00` ou `1800` em `18,00`. Sempre validar o texto renderizado antes de submeter.

## Conecta com
- [[Protocolo_Salarial_Blindado]]
- [[ATS_Triagem_Humana]]

## Relações Tipadas
%% zaedro:typed-links — gerado automaticamente a partir das listas acima; não editar à mão %%
- causes:: [[Protocolo_Salarial_Blindado]]
- inhibits:: [[ATS_Triagem_Humana]]
