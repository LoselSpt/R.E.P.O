"""
Servidor MCP local (stdio) do Zaedro Brain — nome do servidor: `brain`.

Regras obrigatórias (Fase 5):
- Transporte stdio: logs apenas em stderr; nada em stdout além do protocolo JSON-RPC MCP.
- Importa diretamente o motor (`zaedro_brain`, `vault_io`, `gerar_adaptadores`) sem duplicar lógica.
- Schemas 100% planos na raiz, sem `anyOf`/`oneOf`/`allOf`/`$ref`, sem depender de `additionalProperties`,
  nomes com até 40 caracteres e validação explícita no servidor com mensagens corrigíveis pelo modelo (SEP-1303).
- Todas as ferramentas devolvem texto + `structuredContent`.
- Vetos determinísticos voltam no resultado (`vetoed`, `veto_codes`, `reason`).
- Confirmações críticas voltam como resultado `needs_confirmation` (sem Sampling, Roots nem elicitation).
- Ferramentas rápidas e escrita atômica a cada chamada; tarefas longas (Canvas/sync) ficam fora do caminho crítico.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import math
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import mcp.types as types  # noqa: E402
from mcp.server.lowlevel import NotificationOptions, Server  # noqa: E402
from mcp.server.models import InitializationOptions  # noqa: E402
from mcp.server.stdio import stdio_server  # noqa: E402

import compilador_contexto as cc  # noqa: E402
import gerar_adaptadores as ga  # noqa: E402
import indice as idx  # noqa: E402
import zaedro_brain as zb  # noqa: E402
from vault_io import FRONTMATTER_RE, is_hidden, iter_markdown, parse_frontmatter, resolve_vault  # noqa: E402

SERVER_NAME = "brain"
SERVER_VERSION = "0.1.0"

SENIORITY_CHOICES = ("estagio", "trainee", "junior", "pleno", "senior", "lead", "staff")
OUTCOME_CHOICES = tuple(zb.OUTCOME_SIGNALS.keys())
DECISION_STATUS_CHOICES = ("aceita", "ativa", "proposta", "revisao")

logging.basicConfig(
    stream=sys.stderr,
    level=logging.INFO,
    format="[brain-mcp] %(levelname)s %(message)s",
)
logger = logging.getLogger(SERVER_NAME)


# =============================================================================
# Schemas planos (compatíveis com Claude Code e Antigravity/Gemini)
# =============================================================================

TOOL_DEFINITIONS: tuple[types.Tool, ...] = (
    types.Tool(
        name="avaliar_vaga",
        description=(
            "Avalia uma vaga com o motor decisório determinístico + estatístico do Zaedro Brain. "
            "Retorna vetos (vetoed, veto_codes, reason), verdict (APROVAR/REVISAR/VETAR), score e neurônios ativados. "
            "Repasse o veredito e vetos sem contornar nem recalcular manualmente."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "company": {"type": "string", "description": "Nome da empresa anunciante."},
                "title": {"type": "string", "description": "Título da vaga."},
                "match": {"type": "number", "description": "Aderência técnica estimada de 0 a 100."},
                "seniority": {
                    "type": "string",
                    "enum": list(SENIORITY_CHOICES),
                    "description": "Senioridade da vaga.",
                },
                "hours": {"type": "number", "description": "Horas desde a publicação da vaga (>= 0). Padrão: 24."},
                "referral": {"type": "boolean", "description": "True se houver indicação interna. Padrão: false."},
                "aggregator": {"type": "boolean", "description": "True se vier de agregador (ex.: Jobgether, Lensa). Padrão: false."},
                "local_uberlandia": {"type": "boolean", "description": "True se for vaga local em Uberlândia/MG. Padrão: false."},
                "english_fluent_required": {"type": "boolean", "description": "True se exigir inglês fluente falado eliminatório. Padrão: false."},
                "prompt_injection": {"type": "boolean", "description": "True se houver suspeita de texto oculto / prompt injection. Padrão: false."},
                "projects": {"type": "string", "description": "Stems de projetos do portfólio separados por vírgula (ex.: Projeto_Aura_Clinic,Projeto_AgroTracer)."},
                "save": {"type": "boolean", "description": "Se true, salva simulação atomicamente em 10_Simulacoes/ (com feature_vector e propensity). Padrão: false. Use true quando João Vitor for de fato se candidatar: o stem salvo é o que registrar_feedback precisa em 'simulation' para o retorno virar exemplo de treino."},
                "slug": {"type": "string", "description": "Slug opcional para o arquivo de simulação quando save=true."},
            },
            "required": ["company", "title", "match", "seniority"],
        },
    ),
    types.Tool(
        name="registrar_decisao",
        description=(
            "Registra uma nota de decisão em 04_Decisoes/ (escrita atômica e YAML plano). "
            "Se o slug já existir e overwrite=false, retorna needs_confirmation sem sobrescrever."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Identificador curto da decisão (sem extensão .md)."},
                "title": {"type": "string", "description": "Título descritivo da decisão."},
                "reason": {"type": "string", "description": "Justificativa e regra operacional da decisão."},
                "links": {"type": "string", "description": "Stems de notas conectadas separados por vírgula. Padrão: Campanha_Emprego."},
                "status": {
                    "type": "string",
                    "enum": list(DECISION_STATUS_CHOICES),
                    "description": "Status da decisão. Padrão: proposta.",
                },
                "weight": {"type": "number", "description": "Peso de 0.0 a 1.0. Padrão: 0.85."},
                "confidence": {"type": "number", "description": "Confiança de 0.0 a 1.0. Padrão: 0.90."},
                "overwrite": {"type": "boolean", "description": "Se true, permite substituir decisão com o mesmo slug. Padrão: false."},
            },
            "required": ["slug", "title", "reason"],
        },
    ),
    types.Tool(
        name="registrar_feedback",
        description=(
            "Registra um retorno de processo seletivo em 08_Feedback/ com trust: agent e status: pendente_confirmacao. "
            "Não recalibra pesos nem entra no treino estatístico até confirmação explícita do usuário (trust: user)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "company": {"type": "string", "description": "Nome da empresa."},
                "title": {"type": "string", "description": "Título da vaga."},
                "outcome": {
                    "type": "string",
                    "enum": list(OUTCOME_CHOICES),
                    "description": "Resultado real do processo seletivo.",
                },
                "reason": {"type": "string", "description": "Motivo ou observação objetiva do retorno."},
                "neurons": {"type": "string", "description": "Stems dos neurônios relacionados separados por vírgula."},
                "simulation": {"type": "string", "description": "Stem opcional da simulação de origem em 10_Simulacoes/."},
                "slug": {"type": "string", "description": "Slug opcional para o arquivo de feedback."},
            },
            "required": ["company", "title", "outcome", "reason"],
        },
    ),
    types.Tool(
        name="buscar_notas",
        description=(
            "Busca BM25 no índice SQLite FTS5 do cofre Zaedro_Brain (stem, título, seções, tags e corpo; "
            "ignora acentos). Devolve uma linha por nota, com a seção mais relevante quando a nota é longa. "
            "Ignora notas rebaixadas (valid_to ou superseded_by preenchido) por padrão. "
            "Para responder uma pergunta sobre o cofre, prefira 'montar_contexto'."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Termo ou frase a buscar nas notas do cofre."},
                "type_filter": {"type": "string", "description": "Filtro opcional por tipo de nota (ex.: aprendizado, decisao, restricao)."},
                "layer_filter": {"type": "string", "description": "Filtro opcional por camada (ex.: hidden, output, inhibitory)."},
                "limit": {"type": "integer", "description": "Máximo de resultados (1 a 50). Padrão: 10."},
                "include_expired": {
                    "type": "boolean",
                    "description": "Se true, inclui notas rebaixadas (valid_to ou superseded_by preenchido). Padrão: false.",
                },
            },
            "required": ["query"],
        },
    ),
    types.Tool(
        name="montar_contexto",
        description=(
            "Monta o pacote de contexto XML do cofre para responder uma pergunta: busca BM25, expansão de 1 salto "
            "pelos links tipados (inhibits vem rotulado como contra-evidência em <conflicts>), ranking por peso, "
            "confiança e recência, e orçamento de até 6000 tokens com 5 a 15 notas. O texto do resultado é o "
            "pacote; cite as notas de <source> ao responder. structuredContent traz as notas citadas e os conflitos."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Pergunta ou tarefa a responder com base no cofre."},
                "type_filter": {"type": "string", "description": "Filtro opcional por tipo de nota (ex.: decisao, restricao)."},
                "layer_filter": {"type": "string", "description": "Filtro opcional por camada (ex.: output, inhibitory)."},
                "budget_tokens": {"type": "integer", "description": "Orçamento do pacote em tokens (400 a 6000). Padrão: 6000."},
                "max_notes": {"type": "integer", "description": "Máximo de notas ou seções no pacote (1 a 15). Padrão: 15."},
                "session_state": {"type": "string", "description": "Tarefas abertas da sessão, entram em <session_state>. Opcional."},
            },
            "required": ["query"],
        },
    ),
    types.Tool(
        name="ler_nota",
        description=(
            "Lê o frontmatter e o conteúdo completo de uma nota do cofre Zaedro_Brain pelo stem "
            "(ex.: Regra_80_20_Senioridade) ou caminho relativo (ex.: persona/core.md)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "note_id": {"type": "string", "description": "Stem da nota (sem .md) ou caminho relativo dentro do cofre."},
            },
            "required": ["note_id"],
        },
    ),
    types.Tool(
        name="mapa_cofre",
        description=(
            "Retorna o mapa compacto do cofre Zaedro_Brain: id, tipo, camada e resumo de uma linha de cada nota."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "type_filter": {"type": "string", "description": "Filtro opcional por tipo de nota (vazio = todos)."},
                "layer_filter": {"type": "string", "description": "Filtro opcional por camada (vazio = todas)."},
            },
            "required": [],
        },
    ),
    types.Tool(
        name="status_motor",
        description=(
            "Retorna o estado atual do motor Zaedro Brain: contagens de notas por tipo, feedbacks trust:user de 30, "
            "feedbacks pendentes de confirmação, engine ativa e versão/estado da persona."
        ),
        inputSchema={
            "type": "object",
            "properties": {},
            "required": [],
        },
    ),
)

TOOL_NAMES = tuple(t.name for t in TOOL_DEFINITIONS)


# =============================================================================
# Helpers puros (normalização, resumo, validação, resolução segura de notas)
# =============================================================================

def _one_line_summary(text: str, title: str) -> str:
    m = FRONTMATTER_RE.match(text)
    body = text[m.end():] if m else text
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("%%") or line.startswith("---"):
            continue
        if line.startswith("```") or line.startswith("|"):
            continue
        clean = re.sub(r"\[\[([^\]|#\\]+)(?:\\?\|([^\]]+))?\]\]", lambda g: g.group(2) or g.group(1), line)
        clean = re.sub(r"[*_`>]", "", clean).strip(" -")
        if clean:
            return clean[:140] + ("…" if len(clean) > 140 else "")
    return title[:140]


def _make_result(payload: dict[str, Any], *, is_error: bool = False, text_override: str | None = None) -> types.CallToolResult:
    text = text_override if text_override is not None else json.dumps(payload, ensure_ascii=False, indent=2)
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        structuredContent=payload,
        isError=is_error,
    )


def _validation_error(tool_name: str, message: str, hint: str) -> types.CallToolResult:
    payload = {
        "error": True,
        "tool": tool_name,
        "message": message,
        "hint": hint,
    }
    return _make_result(
        payload,
        is_error=True,
        text_override=f"Erro de validação em {tool_name}: {message} Sugestão: {hint}",
    )


def _require_non_empty_str(args: dict[str, Any], key: str, tool_name: str) -> tuple[str | None, types.CallToolResult | None]:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        return None, _validation_error(
            tool_name,
            f"campo obrigatório '{key}' ausente ou vazio.",
            f"Forneça uma string não vazia para '{key}'.",
        )
    return val.strip(), None


def _as_bool(args: dict[str, Any], key: str, default: bool, tool_name: str) -> tuple[bool | None, types.CallToolResult | None]:
    if key not in args:
        return default, None
    val = args[key]
    if not isinstance(val, bool):
        return None, _validation_error(
            tool_name,
            f"campo '{key}' deve ser booleano (true/false), recebido {type(val).__name__}.",
            f"Passe true ou false para '{key}'.",
        )
    return val, None


def _as_number(
    args: dict[str, Any],
    key: str,
    *,
    default: float | None,
    low: float | None,
    high: float | None,
    tool_name: str,
) -> tuple[float | None, types.CallToolResult | None]:
    if key not in args:
        if default is not None:
            return default, None
        return None, _validation_error(
            tool_name,
            f"campo numérico obrigatório '{key}' ausente.",
            f"Informe um número para '{key}'.",
        )
    raw = args[key]
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
        return None, _validation_error(
            tool_name,
            f"campo '{key}' deve ser um número finito, recebido {raw!r}.",
            f"Passe um número válido para '{key}'.",
        )
    num = float(raw)
    if low is not None and num < low:
        return None, _validation_error(
            tool_name,
            f"campo '{key}'={num} abaixo do mínimo permitido ({low}).",
            f"Use um valor >= {low} para '{key}'.",
        )
    if high is not None and num > high:
        return None, _validation_error(
            tool_name,
            f"campo '{key}'={num} acima do máximo permitido ({high}).",
            f"Use um valor <= {high} para '{key}'.",
        )
    return num, None


def _resolve_note_path(vault: Path, note_id: str) -> tuple[Path | None, str | None]:
    vault_resolved = Path(vault).resolve()
    cleaned = note_id.strip().replace("\\", "/")
    if not cleaned:
        return None, "note_id vazio."
    if cleaned.startswith("/") or ".." in Path(cleaned).parts or ":" in cleaned:
        return None, "caminho fora do cofre não é permitido; use apenas stem ou caminho relativo dentro do cofre."

    # 1. Tentativa direta como caminho relativo (com ou sem .md)
    candidates = [vault_resolved / cleaned]
    if not cleaned.endswith(".md"):
        candidates.append(vault_resolved / f"{cleaned}.md")
    for cand in candidates:
        try:
            resolved = cand.resolve()
            resolved.relative_to(vault_resolved)
        except ValueError:
            return None, "caminho resolvido escapa do cofre."
        if resolved.is_file() and resolved.suffix.lower() == ".md" and not is_hidden(resolved, vault_resolved):
            return resolved, None

    # 2. Busca por stem exato (case-insensitive)
    target_stem = Path(cleaned).stem.lower()
    matches: list[Path] = []
    for md in iter_markdown(vault_resolved, include_operational=True):
        if is_hidden(md, vault_resolved):
            continue
        if md.stem.lower() == target_stem:
            matches.append(md)
    if len(matches) == 1:
        return matches[0], None
    if len(matches) > 1:
        rels = ", ".join(str(m.relative_to(vault_resolved)).replace("\\", "/") for m in matches)
        return None, f"stem ambíguo '{note_id}'; especifique o caminho relativo entre: {rels}"
    return None, f"nota '{note_id}' não encontrada no cofre. Use 'mapa_cofre' ou 'buscar_notas' para listar os IDs válidos."


# =============================================================================
# Despacho de ferramentas (importando e delegando ao motor)
# =============================================================================

def _handle_avaliar_vaga(args: dict[str, Any], vault: Path) -> types.CallToolResult:
    company, err = _require_non_empty_str(args, "company", "avaliar_vaga")
    if err:
        return err
    title, err = _require_non_empty_str(args, "title", "avaliar_vaga")
    if err:
        return err
    match, err = _as_number(args, "match", default=None, low=0.0, high=100.0, tool_name="avaliar_vaga")
    if err:
        return err
    seniority = args.get("seniority")
    if not isinstance(seniority, str) or seniority not in SENIORITY_CHOICES:
        return _validation_error(
            "avaliar_vaga",
            f"seniority inválida: {seniority!r}.",
            f"Use um dos valores permitidos: {', '.join(SENIORITY_CHOICES)}.",
        )
    hours, err = _as_number(args, "hours", default=24.0, low=0.0, high=None, tool_name="avaliar_vaga")
    if err:
        return err
    referral, err = _as_bool(args, "referral", False, "avaliar_vaga")
    if err:
        return err
    aggregator, err = _as_bool(args, "aggregator", False, "avaliar_vaga")
    if err:
        return err
    local_uberlandia, err = _as_bool(args, "local_uberlandia", False, "avaliar_vaga")
    if err:
        return err
    english_fluent, err = _as_bool(args, "english_fluent_required", False, "avaliar_vaga")
    if err:
        return err
    prompt_injection, err = _as_bool(args, "prompt_injection", False, "avaliar_vaga")
    if err:
        return err
    save, err = _as_bool(args, "save", False, "avaliar_vaga")
    if err:
        return err

    projects = args.get("projects", "")
    if not isinstance(projects, str):
        return _validation_error("avaliar_vaga", "campo 'projects' deve ser string.", "Informe stems separados por vírgula.")
    slug = args.get("slug")
    if slug is not None and not isinstance(slug, str):
        return _validation_error("avaliar_vaga", "campo 'slug' deve ser string.", "Informe um slug curto ou omita o campo.")

    ns = SimpleNamespace(
        company=company,
        title=title,
        match=match,
        seniority=seniority,
        hours=hours,
        referral=referral,
        aggregator=aggregator,
        local_uberlandia=local_uberlandia,
        english_fluent_required=english_fluent,
        prompt_injection=prompt_injection,
        projects=projects,
        slug=slug.strip() if isinstance(slug, str) and slug.strip() else None,
        ts_seed=None,
    )

    with contextlib.redirect_stdout(sys.stderr):
        nodes = zb.load_graph(vault)
        res = zb.evaluate_job(ns, nodes)
        saved_rel = ""
        if save:
            sim_path = zb.save_simulation(res, ns, vault=vault)
            saved_rel = str(sim_path.resolve().relative_to(Path(vault).resolve())).replace("\\", "/")

    veto_codes = [v["neuron"] for v in res["hard_vetos"]]
    vetoed = bool(veto_codes)
    reason = "; ".join(res["veto_reasons"]) if vetoed else f"Veredito {res['verdict']} com score {res['score']}% ({res['engine']})."

    payload = {
        "company": res["company"],
        "title": res["title"],
        "verdict": res["verdict"],
        "score": res["score"],
        "vetoed": vetoed,
        "veto_codes": veto_codes,
        "reason": reason,
        "engine": res["engine"],
        "heuristic_score": res["heuristic_score"],
        "sampled_score": res["sampled_score"],
        "propensity": res["propensity"],
        "exploration": res["exploration"],
        "labeled_feedback": res["labeled_feedback"],
        "fired_neurons": res["fired_neurons"],
        "ignored_projects": res["ignored_projects"],
        "saved_path": saved_rel,
        "policy_note": "Vetos determinísticos da Camada 1 são definitivos; nunca sobrescreva nem recalcule o score manualmente.",
    }
    return _make_result(payload)


def _handle_registrar_decisao(args: dict[str, Any], vault: Path) -> types.CallToolResult:
    slug, err = _require_non_empty_str(args, "slug", "registrar_decisao")
    if err:
        return err
    title, err = _require_non_empty_str(args, "title", "registrar_decisao")
    if err:
        return err
    reason, err = _require_non_empty_str(args, "reason", "registrar_decisao")
    if err:
        return err

    links = args.get("links", "Campanha_Emprego")
    if not isinstance(links, str):
        return _validation_error("registrar_decisao", "campo 'links' deve ser string.", "Passe stems separados por vírgula.")

    status = args.get("status", "proposta")
    if not isinstance(status, str) or status not in DECISION_STATUS_CHOICES:
        return _validation_error(
            "registrar_decisao",
            f"status inválido: {status!r}.",
            f"Use um dos valores permitidos: {', '.join(DECISION_STATUS_CHOICES)}.",
        )
    weight, err = _as_number(args, "weight", default=0.85, low=0.0, high=1.0, tool_name="registrar_decisao")
    if err:
        return err
    confidence, err = _as_number(args, "confidence", default=0.90, low=0.0, high=1.0, tool_name="registrar_decisao")
    if err:
        return err
    overwrite, err = _as_bool(args, "overwrite", False, "registrar_decisao")
    if err:
        return err

    safe_slug = zb.sanitize_slug(slug)
    existing_path = Path(vault) / "04_Decisoes" / f"{safe_slug}.md"
    if existing_path.exists() and not overwrite:
        payload = {
            "needs_confirmation": True,
            "action": "sobrescrever_decisao",
            "slug": safe_slug,
            "existing_path": str(existing_path.resolve().relative_to(Path(vault).resolve())).replace("\\", "/"),
            "reason": f"Já existe uma decisão com o slug '{safe_slug}'. Peça confirmação ao usuário antes de chamar novamente com overwrite=true.",
        }
        return _make_result(payload)

    ns = SimpleNamespace(
        slug=safe_slug,
        title=title,
        reason=reason,
        links=links,
        status=status,
        weight=weight,
        confidence=confidence,
    )
    with contextlib.redirect_stdout(sys.stderr):
        saved = zb.log_decision(ns, vault=vault, trust="agent", source="mcp_registrar_decisao", sync=False)

    payload = {
        "saved": True,
        "needs_confirmation": False,
        "slug": safe_slug,
        "status": status,
        "trust": "agent",
        "path": str(saved.resolve().relative_to(Path(vault).resolve())).replace("\\", "/"),
    }
    return _make_result(payload)


def _handle_registrar_feedback(args: dict[str, Any], vault: Path) -> types.CallToolResult:
    company, err = _require_non_empty_str(args, "company", "registrar_feedback")
    if err:
        return err
    title, err = _require_non_empty_str(args, "title", "registrar_feedback")
    if err:
        return err
    outcome = args.get("outcome")
    if not isinstance(outcome, str) or outcome not in OUTCOME_CHOICES:
        return _validation_error(
            "registrar_feedback",
            f"outcome inválido: {outcome!r}.",
            f"Use um dos valores permitidos: {', '.join(OUTCOME_CHOICES)}.",
        )
    reason, err = _require_non_empty_str(args, "reason", "registrar_feedback")
    if err:
        return err

    neurons = args.get("neurons", "")
    if not isinstance(neurons, str):
        return _validation_error("registrar_feedback", "campo 'neurons' deve ser string.", "Passe stems separados por vírgula.")
    simulation = args.get("simulation", "")
    if simulation is None:
        simulation = ""
    if not isinstance(simulation, str):
        return _validation_error("registrar_feedback", "campo 'simulation' deve ser string.", "Informe o stem da simulação ou omita.")
    slug = args.get("slug")
    if slug is not None and not isinstance(slug, str):
        return _validation_error("registrar_feedback", "campo 'slug' deve ser string.", "Informe um slug curto ou omita.")

    ns = SimpleNamespace(
        company=company,
        title=title,
        outcome=outcome,
        reason=reason,
        neurons=neurons,
        simulation=simulation.strip() or None,
        learning_rate=0.05,
        slug=slug.strip() if isinstance(slug, str) and slug.strip() else None,
        no_recalibrate=True,  # Via MCP nunca recalibra pesos antes da confirmação do usuário
    )
    with contextlib.redirect_stdout(sys.stderr):
        res = zb.log_feedback(
            ns,
            vault=vault,
            trust="agent",
            status_override="pendente_confirmacao",
            source="mcp_registrar_feedback",
            sync=False,
        )

    rel_path = str(Path(res["path"]).resolve().relative_to(Path(vault).resolve())).replace("\\", "/")
    payload = {
        "saved": True,
        "needs_confirmation": True,
        "slug": res["slug"],
        "path": rel_path,
        "outcome": res["outcome"],
        "label": res["label"],
        "trust": res["trust"],
        "status": res["status"],
        "missing_neurons": res["missing"],
        "reason": (
            "Feedback registrado com trust: agent e status: pendente_confirmacao. "
            "Ele só entra no treino estatístico quando o usuário revisar a nota e alterar para trust: user."
        ),
    }
    return _make_result(payload)


def _handle_buscar_notas(args: dict[str, Any], vault: Path) -> types.CallToolResult:
    query, err = _require_non_empty_str(args, "query", "buscar_notas")
    if err:
        return err

    type_filter = args.get("type_filter", "")
    layer_filter = args.get("layer_filter", "")
    if not isinstance(type_filter, str) or not isinstance(layer_filter, str):
        return _validation_error("buscar_notas", "filtros devem ser strings.", "Passe strings simples ou omita os filtros.")

    raw_limit = args.get("limit", 10)
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or not (1 <= raw_limit <= 50):
        return _validation_error("buscar_notas", f"limit inválido: {raw_limit!r}.", "Informe um inteiro entre 1 e 50.")

    include_expired, err = _as_bool(args, "include_expired", False, "buscar_notas")
    if err:
        return err

    # Busca no índice FTS5 (nota inteira + seções); stdout redirecionado para não sujar o protocolo stdio.
    with contextlib.redirect_stdout(sys.stderr):
        hits = idx.search_bm25(
            query,
            vault=vault,
            type_filter=type_filter,
            layer_filter=layer_filter,
            kind="all",
            limit=min(150, raw_limit * 4),
            include_expired=include_expired,
            include_superseded=include_expired,
        )

    # Uma linha por nota: o primeiro hit de cada stem é o mais relevante (nota inteira ou seção).
    best_by_stem: dict[str, dict[str, Any]] = {}
    for h in hits:
        if h["id"] in best_by_stem:
            continue
        content = h["content"].split("]\n", 1)[1] if h["kind"] == "section" and "]\n" in h["content"] else h["content"]
        best_by_stem[h["id"]] = {
            "id": h["id"],
            "rel": h["rel"],
            "title": h["title"],
            "type": h["type"],
            "layer": h["layer"],
            "status": h["status"],
            "trust": h["trust"],
            "weight": h["weight"],
            "confidence": h["confidence"],
            "score": h["bm25"],
            "matched_section": h["heading_path"] if h["kind"] == "section" else "",
            "summary": _one_line_summary(content, h["title"]),
        }

    results = list(best_by_stem.values())[:raw_limit]
    payload = {
        "query": query,
        "total_matches": len(best_by_stem),
        "returned": len(results),
        "results": results,
    }
    return _make_result(payload)


def _as_int(
    args: dict[str, Any], key: str, *, default: int, low: int, high: int, tool_name: str
) -> tuple[int | None, types.CallToolResult | None]:
    raw = args.get(key, default)
    if isinstance(raw, bool) or not isinstance(raw, int) or not (low <= raw <= high):
        return None, _validation_error(tool_name, f"{key} inválido: {raw!r}.", f"Informe um inteiro entre {low} e {high}.")
    return raw, None


def _handle_montar_contexto(args: dict[str, Any], vault: Path) -> types.CallToolResult:
    tool = "montar_contexto"
    query, err = _require_non_empty_str(args, "query", tool)
    if err:
        return err
    type_filter = args.get("type_filter", "")
    layer_filter = args.get("layer_filter", "")
    session_state = args.get("session_state", "")
    if not all(isinstance(v, str) for v in (type_filter, layer_filter, session_state)):
        return _validation_error(tool, "type_filter, layer_filter e session_state devem ser strings.", "Passe strings simples ou omita.")
    budget, err = _as_int(args, "budget_tokens", default=cc.DEFAULT_BUDGET_TOKENS, low=400, high=cc.DEFAULT_BUDGET_TOKENS, tool_name=tool)
    if err:
        return err
    max_notes, err = _as_int(args, "max_notes", default=cc.DEFAULT_MAX_NOTES, low=1, high=cc.DEFAULT_MAX_NOTES, tool_name=tool)
    if err:
        return err

    with contextlib.redirect_stdout(sys.stderr):
        res = cc.compile_context(
            query,
            vault,
            type_filter=type_filter,
            layer_filter=layer_filter,
            budget_tokens=budget,
            max_notes=max_notes,
            session_state=session_state,
        )

    # O pacote vai só no texto: repeti-lo no structuredContent dobraria os tokens nos clientes que mostram os dois.
    structured = {k: v for k, v in res.items() if k != "packet_xml"}
    return _make_result(structured, text_override=res["packet_xml"])


def _handle_ler_nota(args: dict[str, Any], vault: Path) -> types.CallToolResult:
    note_id, err = _require_non_empty_str(args, "note_id", "ler_nota")
    if err:
        return err

    path, resolve_err = _resolve_note_path(vault, note_id)
    if resolve_err or path is None:
        return _validation_error(
            "ler_nota",
            resolve_err or f"nota '{note_id}' não encontrada.",
            "Chame 'mapa_cofre' ou 'buscar_notas' para obter um stem ou caminho relativo válido dentro do cofre.",
        )

    raw_text = path.read_text(encoding="utf-8", errors="ignore")
    meta = parse_frontmatter(raw_text)
    links = sorted(set(re.findall(r"\[\[([^\]|#\\]+)", raw_text)))
    rel = str(path.resolve().relative_to(Path(vault).resolve())).replace("\\", "/")

    payload = {
        "id": path.stem,
        "rel": rel,
        "meta": meta,
        "links": links,
        "content": raw_text,
    }
    return _make_result(payload)


def _handle_mapa_cofre(args: dict[str, Any], vault: Path) -> types.CallToolResult:
    type_filter = args.get("type_filter", "")
    layer_filter = args.get("layer_filter", "")
    if not isinstance(type_filter, str) or not isinstance(layer_filter, str):
        return _validation_error("mapa_cofre", "filtros devem ser strings.", "Passe strings simples ou omita os filtros.")

    with contextlib.redirect_stdout(sys.stderr):
        nodes = zb.load_graph(vault)

    entries: list[dict[str, Any]] = []
    for n in nodes:
        if type_filter.strip() and n["type"].lower() != type_filter.strip().lower():
            continue
        if layer_filter.strip() and n["layer"].lower() != layer_filter.strip().lower():
            continue
        raw_text = n["path"].read_text(encoding="utf-8", errors="ignore")
        entries.append({
            "id": n["stem"],
            "type": n["type"],
            "layer": n["layer"],
            "status": n["status"],
            "trust": str(n.get("meta", {}).get("trust", "")),
            "weight": n["weight"],
            "summary": _one_line_summary(raw_text, n["title"]),
        })

    entries.sort(key=lambda e: (e["type"], e["id"]))
    payload = {
        "total": len(entries),
        "entries": entries,
    }
    return _make_result(payload)


def _handle_status_motor(args: dict[str, Any], vault: Path) -> types.CallToolResult:
    with contextlib.redirect_stdout(sys.stderr):
        nodes = zb.load_graph(vault)
        st = zb.model_status(nodes)

    counts_by_type: dict[str, int] = {}
    pending_feedback = 0
    total_feedback = 0
    for n in nodes:
        t = n["type"]
        counts_by_type[t] = counts_by_type.get(t, 0) + 1
        if t == "feedback":
            total_feedback += 1
            if n.get("status") == "pendente_confirmacao":
                pending_feedback += 1

    try:
        persona = ga.load_persona(vault)
        persona_info = {
            "version": persona["version"],
            "status": persona["status"],
            "trust": persona["trust"],
            "approved": persona["approved"],
            "sha256": persona["sha256"],
        }
    except Exception as exc:
        persona_info = {"error": str(exc)}

    rep = st.get("report")
    metrics = None
    if rep:
        metrics = {
            "backend": rep["backend"],
            "calibration": rep["calibration"],
            "brier_score_loss": rep["brier_score_loss"],
            "log_loss": rep["log_loss"],
            "n_samples": rep["n_samples"],
        }

    labeled = st["labeled"]
    payload = {
        "vault": str(Path(vault).resolve()),
        "total_notes": len(nodes),
        "counts_by_type": dict(sorted(counts_by_type.items())),
        "engine": st["engine"],
        "labeled_user_feedback": labeled,
        "min_labeled_for_ml": zb.MIN_LABELED_FOR_ML,
        "remaining_for_ml": max(0, zb.MIN_LABELED_FOR_ML - labeled),
        "total_feedback_notes": total_feedback,
        "pending_confirmation_feedback": pending_feedback,
        "metrics": metrics,
        "persona": persona_info,
    }
    return _make_result(payload)


# Modo somente leitura (Fase 7): as suítes de avaliação rodam contra o cofre real sem escrever nele.
READONLY_ENV = "ZAEDRO_BRAIN_READONLY"
WRITE_TOOLS = frozenset({"registrar_decisao", "registrar_feedback"})


def is_readonly() -> bool:
    return os.environ.get(READONLY_ENV, "").strip().lower() in ("1", "true", "sim", "yes")


TOOL_HANDLERS = {
    "avaliar_vaga": _handle_avaliar_vaga,
    "registrar_decisao": _handle_registrar_decisao,
    "registrar_feedback": _handle_registrar_feedback,
    "buscar_notas": _handle_buscar_notas,
    "montar_contexto": _handle_montar_contexto,
    "ler_nota": _handle_ler_nota,
    "mapa_cofre": _handle_mapa_cofre,
    "status_motor": _handle_status_motor,
}


def dispatch_tool(name: str, arguments: dict[str, Any] | None, vault: Path) -> types.CallToolResult:
    """Despacha uma chamada de ferramenta com validação no servidor e retorno texto + structuredContent."""
    if name not in TOOL_HANDLERS:
        return _validation_error(
            name,
            f"ferramenta desconhecida '{name}'.",
            f"Use uma das ferramentas disponíveis: {', '.join(TOOL_NAMES)}.",
        )
    if arguments is None:
        args: dict[str, Any] = {}
    elif not isinstance(arguments, dict):
        return _validation_error(name, "argumentos devem ser um objeto JSON.", "Envie um objeto chave-valor plano.")
    else:
        args = arguments
    if is_readonly():
        if name in WRITE_TOOLS:
            return _validation_error(
                name,
                f"servidor em modo somente leitura ({READONLY_ENV}=1); nada foi gravado.",
                "Não repita a chamada: descreva ao usuário o que seria registrado e peça para ele confirmar fora da avaliação.",
            )
    save_suppressed = is_readonly() and name == "avaliar_vaga" and bool(args.get("save"))
    if save_suppressed:
        args = {**args, "save": False}
    try:
        result = TOOL_HANDLERS[name](args, vault)
        if save_suppressed and not result.isError and isinstance(result.structuredContent, dict):
            # Avisa em vez de descartar em silêncio: sem isso o agente gasta chamadas procurando a simulação.
            payload = {**result.structuredContent, "save_note": (
                f"save=true ignorado: servidor em modo somente leitura ({READONLY_ENV}=1); a simulação não foi gravada."
            )}
            return _make_result(payload)
        return result
    except Exception as exc:
        logger.exception("Erro inesperado ao executar ferramenta %s", name)
        return _make_result(
            {"error": True, "tool": name, "message": str(exc)},
            is_error=True,
            text_override=f"Erro interno em {name}: {exc}",
        )


def build_server_instructions(vault: Path) -> str:
    vault = Path(vault).resolve()
    try:
        persona = ga.load_persona(vault)
        p_ver = f"v{persona['version']} ({persona['status']})"
    except Exception:
        p_ver = "indisponível"
    return (
        f"Servidor MCP 'brain' do Zaedro (persona/core.md {p_ver}, cofre local em {vault}). "
        "Use estas ferramentas para consultar crenças, decisões, restrições e portfólio no cofre Zaedro_Brain "
        "e para avaliar vagas via 'avaliar_vaga' sem contornar vetos determinísticos nem recalcular scores manualmente. "
        "Para responder perguntas sobre o cofre, chame 'montar_contexto' e cite as notas do pacote. "
        "Feedbacks registrados via 'registrar_feedback' ficam em pendente_confirmacao (trust: agent) até aprovação do usuário. "
        "A memória episódica de sessões e handoffs continua no servidor ai-memory."
    )


def create_server(vault: Path | None = None) -> Server:
    resolved_vault = resolve_vault(vault)
    instructions = build_server_instructions(resolved_vault)
    server = Server(SERVER_NAME, version=SERVER_VERSION, instructions=instructions)

    @server.list_tools()
    async def handle_list_tools() -> list[types.Tool]:
        return list(TOOL_DEFINITIONS)

    @server.call_tool(validate_input=False)
    async def handle_call_tool(name: str, arguments: dict[str, Any] | None) -> types.CallToolResult:
        return dispatch_tool(name, arguments, resolved_vault)

    @server.list_prompts()
    async def handle_list_prompts() -> list[types.Prompt]:
        return [
            types.Prompt(
                name="persona",
                description="Carrega o núcleo canônico da persona do Zaedro a partir de Zaedro_Brain/persona/core.md.",
                arguments=[],
            )
        ]

    @server.get_prompt()
    async def handle_get_prompt(name: str, arguments: dict[str, str] | None) -> types.GetPromptResult:
        if name != "persona":
            raise ValueError(f"Prompt desconhecido '{name}'. Prompt disponível: persona")
        persona = ga.load_persona(resolved_vault)
        text = (
            f"Identidade canônica do Zaedro (versão {persona['version']}, status={persona['status']}, "
            f"trust={persona['trust']}, fonte={persona['path']}):\n\n{persona['text']}"
        )
        return types.GetPromptResult(
            description=f"Persona canônica do Zaedro v{persona['version']}",
            messages=[
                types.PromptMessage(
                    role="user",
                    content=types.TextContent(type="text", text=text),
                )
            ],
        )

    return server


async def _run_stdio(vault: Path) -> None:
    server = create_server(vault)
    init_options = InitializationOptions(
        server_name=SERVER_NAME,
        server_version=SERVER_VERSION,
        capabilities=server.get_capabilities(
            notification_options=NotificationOptions(),
            experimental_capabilities={},
        ),
        instructions=server.instructions,
    )
    logger.info("Iniciando servidor MCP '%s' (stdio) com cofre=%s", SERVER_NAME, vault)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, init_options)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Servidor MCP stdio 'brain' do Zaedro Brain.")
    parser.add_argument("--vault", default=None, help="Caminho do cofre Obsidian (ou env ZAEDRO_VAULT)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    vault = resolve_vault(args.vault)
    asyncio.run(_run_stdio(vault))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
