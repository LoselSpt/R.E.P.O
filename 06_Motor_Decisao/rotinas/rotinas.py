"""
Rotinas do Zaedro (Fase 8). Determinísticas (sem LLM) primeiro; depois briefing diário e consolidação ("sono").

Regras comuns:
- toda escrita passa por `ctx.acao(...)` (kill switch + lista permitida);
- em `--dry-run` nada é escrito: as rotinas só calculam e descrevem;
- texto de notificação vem de template; texto de LLM só entra em `Runs/` marcado e validado por schema;
- mudanças em notas curadas nunca são aplicadas aqui: viram itens na `Inbox/`.
"""
from __future__ import annotations

import contextlib
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
for p in (str(MOTOR_DIR), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import indice as idx  # noqa: E402
import llm  # noqa: E402
import nucleo  # noqa: E402
import zaedro_brain as zb  # noqa: E402
from notificacao import TelegramNotifier, digest_text  # noqa: E402
from vault_io import parse_frontmatter  # noqa: E402

STALE_DAYS = 180
WIKILINK_RE = re.compile(r"\[\[([^\]|#\\]+)")
# Links dentro de blocos de código ou inline code são exemplos, não arestas do grafo.
CODE_RE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)


def _quiet() -> contextlib.AbstractContextManager:
    """As funções do motor imprimem progresso em stdout; nas rotinas isso vai para stderr (log do agendador)."""
    return contextlib.redirect_stdout(sys.stderr)


# =============================================================================
# Determinísticas
# =============================================================================

def rotina_sync_dashboard(ctx: nucleo.Contexto) -> None:
    nodes = zb.load_graph(ctx.vault)
    ctx.metricas["itens"] = len(nodes)
    ctx.acao("regenerar_derivados")
    if ctx.dry_run:
        ctx.linha(f"- (dry-run) Regeneraria dashboard, comunidades e Canvas para {len(nodes)} notas.")
        return
    with _quiet():
        zb.sync_dashboard(nodes, vault=ctx.vault, regenerate=True)
    ctx.linha(f"- Dashboard, comunidades e Canvas regenerados para {len(nodes)} notas.")


def rotina_retreino(ctx: nucleo.Contexto) -> None:
    nodes = zb.load_graph(ctx.vault)
    with _quiet():
        st = zb.model_status(nodes)
    ctx.metricas["itens"] = st["labeled"]
    ctx.linha(f"- Motor: `{st['engine']}` · feedbacks rotulados (`trust: user` + `feature_vector`): {st['labeled']}/{zb.MIN_LABELED_FOR_ML}.")
    if st["report"]:
        rep = st["report"]
        ctx.linha(f"- L2 + Platt: brier {rep['brier_score_loss']:.4f} (base {rep['baseline_brier']:.4f}) · log_loss {rep['log_loss']:.4f}.")
    elif st["reason"]:
        ctx.linha(f"- Thompson Sampling sobre os pesos do YAML: {st['reason']}.")
    previous = ctx.estado.get("motor_engine")
    if previous and previous != st["engine"]:
        ctx.notificar("motor_trocou", {"de": previous, "para": st["engine"], "rotulados": st["labeled"]}, nivel="alerta",
                      chave=f"{previous}->{st['engine']}:{ctx.dia}")
    if not ctx.dry_run:
        ctx.estado.set("motor_engine", st["engine"])


def rotina_indice(ctx: nucleo.Contexto) -> None:
    ctx.acao("regenerar_derivados")
    if ctx.dry_run:
        ctx.linha("- (dry-run) Garantiria o índice FTS5 sincronizado com a assinatura do cofre.")
        return
    idx.ensure_index(ctx.vault)
    stats = idx.get_index_stats(ctx.vault)
    ctx.metricas["itens"] = int(stats.get("notes", 0) or 0)
    ctx.linha(f"- Índice: {stats['notes']} notas, {stats['sections']} seções, {stats['edges']} arestas (schema v{stats['schema_version']}).")


def rotina_saude(ctx: nucleo.Contexto) -> None:
    """Alarme de 'nenhuma execução bem-sucedida' na janela esperada e resumo de erros nas últimas 24 h."""
    grace_key = "saude_primeira_execucao"
    first = ctx.estado.get(grace_key)
    if first is None and not ctx.dry_run:
        ctx.estado.set(grace_key, ctx.now.isoformat())
        first = ctx.now.isoformat()
    first_dt = datetime.fromisoformat(first) if first else ctx.now
    checked = 0
    for nome, r in ctx.cfg["rotinas"].items():
        if nome == ctx.rotina:
            continue
        checked += 1
        hours = float(r.get("janela_esperada_h", 26))
        last = ctx.estado.last_success(nome)
        # Carência: rotina recém-instalada ainda não teve tempo de rodar
        if nucleo.window_overdue(last, hours, ctx.now, first_run_grace=first_dt + timedelta(hours=hours)):
            ctx.notificar("sem_execucao_ok", {"alvo": nome, "horas": int(hours)}, nivel="alerta", chave=f"{nome}:{ctx.dia}")
            ctx.linha(f"- `{nome}`: sem execução bem-sucedida dentro de {int(hours)} h.")
        else:
            ctx.linha(f"- `{nome}`: ok (última bem-sucedida: {last.isoformat(timespec='minutes') if last else 'carência inicial'}).")
    recent = ctx.estado.runs_since(ctx.now - timedelta(hours=24))
    bad = [r for r in recent if r["status"] in ("erro", "violacao_acao", "violacao_protegido")]
    if bad:
        names = ",".join(sorted({r["rotina"] for r in bad}))
        ctx.notificar("execucoes_com_erro", {"n": len(bad), "rotinas": names}, nivel="alerta", chave=f"erros:{ctx.dia}:{len(bad)}")
    ctx.metricas["itens"] = checked


def rotina_resumo_diario(ctx: nucleo.Contexto, notifier: TelegramNotifier | None = None) -> None:
    notifier = notifier or TelegramNotifier(ctx.cfg["telegram"]["token_env"], ctx.cfg["telegram"]["chat_env"])
    pend = ctx.estado.pending_notifications()
    ctx.metricas["itens"] = len(pend)
    ctx.acao("notificar")
    if ctx.dry_run:
        ctx.linha(f"- (dry-run) Enviaria resumo com {len(pend)} notificação(ões).")
        return
    if not notifier.configured():
        ctx.linha(f"- Telegram não configurado (faltam {', '.join(notifier.missing())}); {len(pend)} notificação(ões) seguem na fila.")
        return
    ok, status = notifier.send(digest_text(pend, ctx.dia))
    if ok:
        ctx.estado.mark_sent([int(r["id"]) for r in pend])
    ctx.linha(f"- Resumo diário enviado: {'sim' if ok else 'não'} ({status}); {len(pend)} item(ns).")


# =============================================================================
# Fatos determinísticos (compartilhados pelo briefing e pela consolidação)
# =============================================================================

def inbox_pending(vault: Path) -> list[str]:
    inbox = Path(vault) / "Inbox"
    if not inbox.is_dir():
        return []
    out = []
    for md in sorted(inbox.glob("*.md")):
        if str(parse_frontmatter(md.read_text(encoding="utf-8", errors="ignore")).get("status", "")) == "pendente":
            out.append(md.stem)
    return out


def collect_facts(ctx: nucleo.Contexto) -> dict[str, Any]:
    nodes = zb.load_graph(ctx.vault)
    with _quiet():
        st = zb.model_status(nodes)
    week_ago = (ctx.now.date() - timedelta(days=7)).isoformat()
    recent_fb = [n["stem"] for n in nodes if n["type"] == "feedback" and str(n.get("updated", "")) >= week_ago]
    runs = ctx.estado.runs_since(ctx.now - timedelta(hours=24))
    return {
        "dia": ctx.dia,
        "notas": len(nodes),
        "motor": st["engine"],
        "rotulados": st["labeled"],
        "minimo_para_ml": zb.MIN_LABELED_FOR_ML,
        "feedbacks_7_dias": recent_fb[:20],
        "inbox_pendente": inbox_pending(ctx.vault)[:20],
        "execucoes_24h": [{"rotina": r["rotina"], "status": r["status"]} for r in runs][-20:],
    }


# =============================================================================
# Briefing diário (linguagem)
# =============================================================================

BRIEFING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "resumo": {"type": "string", "minLength": 20, "maxLength": 700},
        "prioridades": {"type": "array", "maxItems": 5, "items": {"type": "string", "maxLength": 180}},
    },
    "required": ["resumo", "prioridades"],
    "additionalProperties": False,
}


def rotina_briefing_diario(ctx: nucleo.Contexto, caller: Callable[..., dict[str, Any]] | None = None) -> None:
    facts = collect_facts(ctx)
    ctx.metricas["itens"] = len(facts["feedbacks_7_dias"]) + len(facts["inbox_pendente"])
    ctx.linha("### Fatos do dia (montados pelo Python)")
    ctx.linha(f"- Notas: {facts['notas']} · Motor: `{facts['motor']}` ({facts['rotulados']}/{facts['minimo_para_ml']} rotulados)")
    ctx.linha(f"- Inbox pendente: {len(facts['inbox_pendente'])} · Feedbacks nos últimos 7 dias: {len(facts['feedbacks_7_dias'])}")
    ctx.linha(f"- Execuções nas últimas 24 h: {len(facts['execucoes_24h'])}")
    ctx.check_stop()
    if ctx.dry_run:
        ctx.linha("- (dry-run) Chamaria o Claude para o resumo.")
        return
    prompt = (
        "Você é o Zaedro preparando o briefing diário do João Vitor. Os fatos abaixo foram montados pelo código e são "
        "dados internos confiáveis. Se precisar de contexto, use apenas as ferramentas de leitura do servidor brain. "
        "Escreva em português, tom direto, sem inventar números que não estejam nos fatos ou nas notas.\n"
        f"<fatos>{json.dumps(facts, ensure_ascii=False)}</fatos>"
    )
    caller = caller or llm.call_claude
    res = caller(prompt, BRIEFING_SCHEMA, vault=ctx.vault, state_dir=nucleo.state_dir(ctx.vault),
                 model=ctx.cfg.get("modelo_llm", "sonnet"), budget_usd=float(ctx.cfg_rotina["orcamento_usd"]),
                 timeout_s=int(ctx.cfg_rotina.get("timeout_s", 600)))
    _account_llm(ctx, res)
    if res["ok"]:
        ctx.linha("### Resumo (gerado pelo Claude, schema validado)")
        ctx.linha(res["dados"]["resumo"].strip())
        if res["dados"]["prioridades"]:
            ctx.linha("### Prioridades sugeridas (Claude)")
            ctx.linha("\n".join(f"- {p.strip()}" for p in res["dados"]["prioridades"]))
    else:
        ctx.linha("- Resumo do Claude indisponível; ficam só os fatos acima.")
    ctx.notificar("briefing_pronto", {"inbox": len(facts["inbox_pendente"]), "feedbacks": len(facts["feedbacks_7_dias"])}, chave=ctx.dia)


def _account_llm(ctx: nucleo.Contexto, res: dict[str, Any]) -> None:
    ctx.metricas["custo_usd"] += float(res.get("custo_usd", 0.0))
    ctx.metricas["tokens"] += int(res.get("tokens", 0))
    ctx.metricas["negacoes"] += int(res.get("negacoes", 0))
    if not res["ok"]:
        motivo = ",".join(m.split(":")[0] for m in res["motivos"]) or "desconhecido"
        ctx.notificar("llm_saude", {"motivo": motivo}, nivel="alerta", chave=f"{ctx.dia}:{motivo}")


# =============================================================================
# Consolidação da memória ("sono")
# =============================================================================

CONSOLIDATION_SCHEMA_BASE: dict[str, Any] = {
    "type": "object",
    "properties": {
        "propostas": {
            "type": "array", "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "nota": {"type": "string", "maxLength": 120},
                    "tipo": {"type": "string", "enum": ["rebaixar", "mesclar", "ligar", "revisar"]},
                    "justificativa": {"type": "string", "maxLength": 300},
                },
                "required": ["nota", "tipo", "justificativa"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["propostas"],
    "additionalProperties": False,
}

SENSITIVE_TYPES = frozenset({"persona", "restricao", "decisao"})


def detect_issues(vault: Path, today: date) -> list[dict[str, Any]]:
    """Detectores determinísticos. Cada problema vira um item de Inbox (nada em nota curada é alterado aqui)."""
    nodes = zb.load_graph(vault)
    stems = {n["stem"] for n in nodes}
    inbound: dict[str, int] = {s: 0 for s in stems}
    issues: list[dict[str, Any]] = []
    for n in nodes:
        text = n["path"].read_text(encoding="utf-8", errors="ignore")
        targets = {t.strip() for t in WIKILINK_RE.findall(CODE_RE.sub(" ", text))}
        for t in targets:
            if t in inbound and t != n["stem"]:
                inbound[t] += 1
        broken = sorted(t for t in targets if t not in stems and t != "00_Dashboard_Zaedro" and not t.startswith(("Inbox/", "Runs/")))
        if broken:
            issues.append({"tipo": "link_quebrado", "nota": n["stem"], "detalhe": ", ".join(broken[:5]),
                           "titulo": f"Links quebrados em {n['stem']}", "risco": "baixo"})
        meta = n["meta"]
        if n["type"] == "feedback" and str(meta.get("trust", "")) == "user" and "feature_vector" not in meta:
            issues.append({"tipo": "feedback_sem_vetor", "nota": n["stem"], "detalhe": str(meta.get("source", "?")),
                           "titulo": f"Feedback {n['stem']} marcado trust: user sem feature_vector (não treina)", "risco": "confianca"})
        if n["type"] in SENSITIVE_TYPES and str(meta.get("trust", "")) not in ("user", "verified"):
            issues.append({"tipo": "confianca_baixa_em_regra", "nota": n["stem"], "detalhe": str(meta.get("trust", "")),
                           "titulo": f"{n['type']} {n['stem']} com trust '{meta.get('trust', '')}'", "risco": "confianca"})
        updated = str(meta.get("updated", ""))[:10]
        try:
            age = (today - date.fromisoformat(updated)).days if updated else None
        except ValueError:
            age = None
        # O parser devolve [] para `valid_to: ""`; str([]) == "[]" seria truthy e desligaria o detector.
        demoted = idx._norm_str_field(meta.get("valid_to")) or idx._norm_str_field(meta.get("superseded_by"))
        if age is not None and age > STALE_DAYS and not demoted and n["type"] not in ("persona", "hub", "plano"):
            issues.append({"tipo": "nota_antiga", "nota": n["stem"], "detalhe": f"{age} dias (updated {updated})",
                           "chave": f"updated={updated}",  # estável entre execuções; a idade muda todo dia
                           "titulo": f"{n['stem']} sem atualização há {age} dias (candidata a valid_to)", "risco": "rebaixar"})
    for n in nodes:
        if inbound.get(n["stem"], 0) == 0 and not n["links"] and n["type"] not in ("hub", "plano", "persona"):
            issues.append({"tipo": "nota_orfa", "nota": n["stem"], "detalhe": "sem links de entrada nem de saída",
                           "titulo": f"{n['stem']} está isolada no grafo", "risco": "baixo"})
    return issues


ISSUE_ADVICE = {
    "link_quebrado": "Corrigir o nome do link ou criar a nota de destino.",
    "feedback_sem_vetor": "Confirmar se o feedback foi registrado por você. Sem `feature_vector` ele não entra no treino; se veio de teste ou de agente, rebaixar `trust` para `agent`.",
    "confianca_baixa_em_regra": "Regras, decisões e persona só valem com `trust: user` ou `verified`. Revisar e reclassificar.",
    "nota_antiga": "Se a nota não vale mais, preencher `valid_to` (rebaixar em vez de apagar).",
    "nota_orfa": "Ligar a nota a um domínio ou comunidade, ou rebaixá-la.",
}


def rotina_consolidacao_memoria(ctx: nucleo.Contexto, caller: Callable[..., dict[str, Any]] | None = None) -> None:
    # 1. Baixo risco, aplicado sozinho: derivados (índice) a partir das notas
    ctx.acao("regenerar_derivados")
    if not ctx.dry_run:
        idx.ensure_index(ctx.vault)
    # 2. Detectores determinísticos -> Inbox
    issues = detect_issues(ctx.vault, ctx.now.date())
    created = 0
    for it in issues:
        ctx.check_stop()
        corpo = (
            f"- **Tipo:** `{it['tipo']}` · **Risco:** `{it['risco']}`\n- **Nota:** [[{it['nota']}]]\n"
            f"- **Detalhe:** {nucleo.safe_field(it['detalhe'], 200)}\n- **Sugestão:** {ISSUE_ADVICE[it['tipo']]}"
        )
        if ctx.inbox(it["titulo"], corpo, item_chave=f"{it['tipo']}|{it['nota']}|{it.get('chave', it['detalhe'])}", tipo=it["tipo"], campos={"nota": it["nota"]}):
            created += 1
    ctx.linha(f"- Detectores: {len(issues)} problema(s); {created} item(ns) novo(s) na Inbox (os demais já estavam lá).")
    # 3. Propostas do Claude (opcional), também só para a Inbox
    if ctx.cfg_rotina.get("usar_llm") and not ctx.dry_run:
        nodes = zb.load_graph(ctx.vault)
        stems = sorted(n["stem"] for n in nodes if n["type"] not in ("hub", "plano", "persona"))
        schema = json.loads(json.dumps(CONSOLIDATION_SCHEMA_BASE))
        schema["properties"]["propostas"]["items"]["properties"]["nota"]["enum"] = stems
        catalog = [{"id": n["stem"], "tipo": n["type"], "titulo": n["title"], "atualizada": n["updated"]} for n in nodes if n["stem"] in stems]
        prompt = (
            "Você é o Zaedro fazendo a consolidação semanal da memória do cofre (sem acesso à web). Proponha até 5 ajustes "
            "de higiene (rebaixar nota desatualizada, mesclar quase duplicatas, ligar notas relacionadas, revisar conteúdo). "
            "Use as ferramentas de leitura do brain para conferir antes de propor. Nada será aplicado sem aprovação humana.\n"
            f"<catalogo>{json.dumps(catalog, ensure_ascii=False)}</catalogo>"
        )
        caller = caller or llm.call_claude
        res = caller(prompt, schema, vault=ctx.vault, state_dir=nucleo.state_dir(ctx.vault),
                     model=ctx.cfg.get("modelo_llm", "sonnet"), budget_usd=float(ctx.cfg_rotina["orcamento_usd"]),
                     timeout_s=int(ctx.cfg_rotina.get("timeout_s", 900)))
        _account_llm(ctx, res)
        if res["ok"]:
            for prop in res["dados"]["propostas"]:
                corpo = (
                    f"- **Proposta do Claude (schema validado):** `{prop['tipo']}` em [[{prop['nota']}]]\n"
                    f"- **Justificativa:** {prop['justificativa'].strip()}"
                )
                if ctx.inbox(f"Proposta: {prop['tipo']} {prop['nota']}", corpo,
                             item_chave=f"llm|{prop['tipo']}|{prop['nota']}", tipo=f"proposta_{prop['tipo']}", campos={"nota": prop["nota"]}):
                    created += 1
            ctx.linha(f"- Claude: {len(res['dados']['propostas'])} proposta(s) validada(s).")
    if created:
        ctx.notificar("inbox_novos", {"n": created}, chave=ctx.run_id)


REGISTRY: dict[str, Callable[[nucleo.Contexto], None]] = {
    "sync_dashboard": rotina_sync_dashboard,
    "retreino": rotina_retreino,
    "indice": rotina_indice,
    "saude": rotina_saude,
    "briefing_diario": rotina_briefing_diario,
    "consolidacao_memoria": rotina_consolidacao_memoria,
    "resumo_diario": rotina_resumo_diario,
}
DETERMINISTIC_ORDER = ("indice", "sync_dashboard", "retreino", "saude")
