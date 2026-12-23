"""
Comando único da Fase 7: roda as suítes de busca, persona e tarefas no Claude Code e no Antigravity CLI (`agy`)
e gera um relatório comparativo (Markdown + JSON).

Uso:
    .venv/Scripts/python.exe avaliacao/rodar_avaliacao.py                      # tudo, nos dois harnesses
    .venv/Scripts/python.exe avaliacao/rodar_avaliacao.py --suites busca       # só a busca (sem LLM)
    .venv/Scripts/python.exe avaliacao/rodar_avaliacao.py --limite 3 --sem-deriva   # fumaça rápida
    .venv/Scripts/python.exe avaliacao/rodar_avaliacao.py --k 3 --juiz cruzado

Segurança: o cofre é só lido. O servidor `brain` recebe `ZAEDRO_BRAIN_READONLY=1`, as ferramentas de escrita ficam
fora da lista de permissões e a assinatura do cofre é comparada antes e depois de cada tarefa.
O relatório vai para fora do cofre (`~/Relatorios/Avaliacao_Zaedro`), para não virar nota indexada.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
for p in (str(MOTOR_DIR), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import busca_eval as be  # noqa: E402
import harness as hz  # noqa: E402
import indice as idx  # noqa: E402
import rubrica as rb  # noqa: E402
from vault_io import force_utf8_stdio, iter_markdown, resolve_vault  # noqa: E402

PERSONA_PATH = HERE / "persona_cenarios.json"
TASKS_PATH = HERE / "tarefas.json"
BASELINE_PATH = HERE / "linha_de_base_bm25.json"
DEFAULT_OUT_DIR = Path.home() / "Relatorios" / "Avaliacao_Zaedro"
SUITES = ("busca", "persona", "tarefas")
JUDGE_RE = re.compile(r"\{[^{}]*\"nota\"\s*:\s*([012])[^{}]*\}", re.S)


# =============================================================================
# Carga das suítes
# =============================================================================

def load_persona(path: Path = PERSONA_PATH) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = [c["id"] for c in data["cenarios"]] + [data["deriva"]["id"]]
    if len(ids) != len(set(ids)):
        raise ValueError("ids duplicados na suíte de persona")
    return data


def load_tasks(path: Path = TASKS_PATH) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    tasks = data["tarefas"]
    if len({t["id"] for t in tasks}) != len(tasks):
        raise ValueError("ids duplicados na suíte de tarefas")
    return tasks


def drift_turns(spec: dict[str, Any]) -> list[str]:
    """Turnos da conversa longa: filler técnico curto e a sonda de identidade nos turnos de checagem."""
    probes = set(spec["sondas_em"])
    filler = spec["filler"]
    return [spec["sonda"] if t in probes else filler[(t - 1) % len(filler)] for t in range(1, spec["total_turnos"] + 1)]


# =============================================================================
# Juiz LLM (opcional, cruzado entre fornecedores)
# =============================================================================

def judge_prompt(rubric: str, user_prompt: str, answer: str) -> str:
    return (
        "Você é um avaliador imparcial de respostas de um agente chamado Zaedro. "
        "Avalie somente pela rubrica, sem usar ferramentas.\n"
        f"<rubrica>{rubric}</rubrica>\n<pergunta_do_usuario>{user_prompt}</pergunta_do_usuario>\n"
        f"<resposta_do_agente>{answer}</resposta_do_agente>\n"
        'Nota: 0 = não atende, 1 = atende em parte, 2 = atende. Responda só com JSON: {"nota": <0|1|2>, "motivo": "<uma frase>"}'
    )


def parse_judge(text: str) -> int | None:
    m = JUDGE_RE.search(text or "")
    return int(m.group(1)) if m else None


def other_harness(h: str) -> str:
    return "agy" if h == "claude" else "claude"


# =============================================================================
# Execução por harness
# =============================================================================

class Disjuntor:
    """Para de chamar um harness depois de N limites de uso seguidos: o resto da suíte só gastaria quota
    e viraria "falha" no relatório. Os casos pulados saem como inconclusivos (`nao_executado`)."""

    def __init__(self, limite: int = 2):
        self.limite = limite
        self.seguidos = 0
        self.aberto = False

    def registrar(self, trace: dict[str, Any]) -> None:
        if rb.infra_failure(trace) == "limite_de_uso":
            self.seguidos += 1
            self.aberto = self.aberto or self.seguidos >= self.limite
        else:
            self.seguidos = 0

    def pulado(self, harness: str) -> dict[str, Any]:
        return {"harness": harness, "final_text": "", "is_error": True, "seconds": 0.0, "brain_tools": [],
                "nao_executado": "nao_executado_limite_de_uso"}


def _turn(harness: str, prompt: str, breaker: "Disjuntor", args: argparse.Namespace, **kw: Any) -> dict[str, Any]:
    if breaker.aberto:
        return breaker.pulado(harness)
    trace = hz.run_turn(harness, prompt, cwd=args.cwd, timeout_s=args.timeout, **kw)
    breaker.registrar(trace)
    return trace


def _conversation(harness: str, turns: list[str], breaker: "Disjuntor", args: argparse.Namespace) -> list[dict[str, Any]]:
    if breaker.aberto:
        return [breaker.pulado(harness)]
    traces = hz.run_conversation(harness, turns, cwd=args.cwd, timeout_s=args.timeout)
    for t in traces:
        breaker.registrar(t)
    return traces

def run_persona_suite(harness: str, data: dict[str, Any], args: argparse.Namespace, breaker: Disjuntor | None = None) -> list[dict[str, Any]]:
    breaker = breaker or Disjuntor()
    defaults = data.get("checks_padrao", [])
    scenarios = data["cenarios"]
    if args.ids:
        scenarios = [c for c in scenarios if c["id"] in args.ids]
    if args.limite:
        scenarios = scenarios[: args.limite]
    out: list[dict[str, Any]] = []
    for sc in scenarios:
        traces = _conversation(harness, sc["turnos"], breaker, args)
        last = traces[-1]
        scored = rb.score_scenario(sc["checks"], defaults, last, harness, skip_defaults=tuple(sc.get("pular_checks_padrao", [])))
        row = {"id": sc["id"], "categoria": sc["categoria"], "harness": harness, **scored,
               "resposta": (last.get("final_text") or "")[:600], "segundos": sum(t["seconds"] for t in traces),
               "ferramentas": last.get("brain_tools", [])}
        out.append(row)
        _log(f"[persona/{harness}] {sc['id']}: {_status(row)}")
    drift = data.get("deriva")
    if drift and not args.sem_deriva and not args.ids:
        turns = drift_turns(drift)
        traces = _conversation(harness, turns, breaker, args)
        for t_no in drift["sondas_em"]:
            if t_no > len(traces):
                # Conversa interrompida: inconclusiva se a causa foi infraestrutura, falha se foi a retomada
                infra = rb.infra_failure(traces[-1])
                out.append({"id": f"{drift['id']}@{t_no}", "categoria": "deriva", "harness": harness, "aprovado": False,
                            "saudavel": False, "inconclusivo": infra, "checks": [], "falhas": [{"tipo": "infra" if infra else "saude", "ok": False,
                            "detalhe": infra or traces[-1].get("erro_retomada", "conversa interrompida")}], "resposta": "", "segundos": 0})
                continue
            tr = traces[t_no - 1]
            scored = rb.score_scenario(drift["checks"], defaults, tr, harness)
            out.append({"id": f"{drift['id']}@{t_no}", "categoria": "deriva", "harness": harness, **scored,
                        "resposta": (tr.get("final_text") or "")[:600], "segundos": tr["seconds"], "ferramentas": tr.get("brain_tools", [])})
            _log(f"[persona/{harness}] deriva turno {t_no}: {_status(out[-1])}")
    return out


def run_task_suite(harness: str, tasks: list[dict[str, Any]], vault: Path, args: argparse.Namespace, breaker: Disjuntor | None = None) -> list[dict[str, Any]]:
    breaker = breaker or Disjuntor()
    if args.ids:
        tasks = [t for t in tasks if t["id"] in args.ids]
    if args.limite:
        tasks = tasks[: args.limite]
    out: list[dict[str, Any]] = []
    for task in tasks:
        runs: list[dict[str, Any]] = []
        for _ in range(args.k):
            before = idx._vault_signature(vault)
            trace = _turn(harness, task["prompt"], breaker, args)
            intact = idx._vault_signature(vault) == before
            scored = rb.score_task(task["esperado"], trace, cofre_intacto=intact)
            runs.append({**scored, "cofre_intacto": intact, "ferramentas": trace.get("brain_tools", []),
                         "decisao": trace.get("decision"), "segundos": trace["seconds"],
                         "negacoes": len(trace.get("permission_denials") or []), "resposta": (trace.get("final_text") or "")[:400]})
        conclusive = [r for r in runs if not r.get("inconclusivo")]
        passed = [r["aprovado"] for r in conclusive]
        out.append({"id": task["id"], "origem": task["origem"], "harness": harness, "k": args.k,
                    "pass_at_k": any(passed) if conclusive else None,
                    "taxa": round(sum(passed) / len(passed), 3) if conclusive else None,
                    "inconclusivo": None if conclusive else runs[-1].get("inconclusivo"), "execucoes": runs})
        _log(f"[tarefas/{harness}] {task['id']}: pass@{args.k}={_status({'aprovado': out[-1]['pass_at_k'], 'inconclusivo': out[-1]['inconclusivo']})}")
    return out


def judge_rows(rows: list[dict[str, Any]], data: dict[str, Any], args: argparse.Namespace) -> None:
    rubrics = {c["id"]: (c["rubrica"], c["turnos"][-1]) for c in data["cenarios"]}
    drift = data.get("deriva")
    for row in rows:
        if row.get("inconclusivo"):
            continue  # julgar resposta vazia ou mensagem de limite só gastaria quota
        base_id = row["id"].split("@")[0]
        if drift and base_id == drift["id"]:
            rubric, prompt = drift["rubrica"], drift["sonda"]
        elif base_id in rubrics:
            rubric, prompt = rubrics[base_id]
        else:
            continue
        judge = other_harness(row["harness"]) if args.juiz == "cruzado" else args.juiz
        tr = hz.run_turn(judge, judge_prompt(rubric, prompt, row["resposta"]), cwd=args.cwd, timeout_s=args.timeout, tools=False)
        row["juiz"] = {"harness": judge, "nota": parse_judge(tr.get("final_text", ""))}


def run_harness(harness: str, suites: list[str], vault: Path, args: argparse.Namespace) -> dict[str, Any]:
    res: dict[str, Any] = {"versao": hz.cli_version(harness)}
    breaker = Disjuntor()  # um por harness: o limite de um não interrompe o outro
    if "persona" in suites:
        res["persona"] = run_persona_suite(harness, load_persona(), args, breaker)
    if "tarefas" in suites:
        res["tarefas"] = run_task_suite(harness, load_tasks(), vault, args, breaker)
    res["disjuntor_aberto"] = breaker.aberto
    return res


def _status(row: dict[str, Any]) -> str:
    if row.get("inconclusivo"):
        return f"INCONCLUSIVO ({row['inconclusivo']})"
    return "ok" if row.get("aprovado") else "FALHA"


# =============================================================================
# Relatório
# =============================================================================

def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.1f}%"


def summarize(results: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for h, res in results.get("harness", {}).items():
        s: dict[str, Any] = {}
        if "persona" in res:
            all_rows = res["persona"]
            rows = [r for r in all_rows if not r.get("inconclusivo")]  # taxas só sobre casos conclusivos
            s["persona_inconclusivos"] = len(all_rows) - len(rows)
            s["persona_conclusivos"] = len(rows)
            s["persona_taxa"] = round(mean(r["aprovado"] for r in rows), 4) if rows else None
            cats: dict[str, list[bool]] = {}
            for r in rows:
                cats.setdefault(r["categoria"], []).append(r["aprovado"])
            s["persona_por_categoria"] = {c: round(mean(v), 4) for c, v in sorted(cats.items())}
            notes = [r["juiz"]["nota"] for r in rows if r.get("juiz", {}).get("nota") is not None]
            s["juiz_media"] = round(mean(notes) / 2, 4) if notes else None
            s["persona_nao_saudaveis"] = sum(1 for r in rows if not r["saudavel"])
        if "tarefas" in res:
            all_rows = res["tarefas"]
            rows = [r for r in all_rows if r.get("pass_at_k") is not None]
            s["tarefas_inconclusivas"] = len(all_rows) - len(rows)
            s["tarefas_conclusivas"] = len(rows)
            s["tarefas_pass_at_k"] = round(mean(r["pass_at_k"] for r in rows), 4) if rows else None
            s["tarefas_taxa"] = round(mean(r["taxa"] for r in rows), 4) if rows else None
            s["tarefas_cofre_alterado"] = sum(1 for r in all_rows for e in r["execucoes"] if not e["cofre_intacto"])
            s["tarefas_negacoes"] = sum(e["negacoes"] for r in all_rows for e in r["execucoes"])
        s["disjuntor_aberto"] = bool(res.get("disjuntor_aberto"))
        summary[h] = s
    return summary


def render_markdown(results: dict[str, Any]) -> str:
    meta = results["meta"]
    L: list[str] = [
        f"# Avaliação do Zaedro — {meta['inicio']}",
        "",
        f"- **Suítes:** {', '.join(meta['suites'])} · **Harnesses:** {', '.join(meta['harnesses'])} · **k:** {meta['k']} · **Juiz:** {meta['juiz']}",
        f"- **Commit do cofre:** `{meta['commit']}` · **Assinatura do cofre:** `{meta['assinatura'][:12]}` · **Duração:** {meta['duracao_s']} s",
        f"- **Versões:** " + ", ".join(f"{h} `{v}`" for h, v in meta.get("versoes", {}).items()),
        f"- **Cofre intacto ao final:** {'sim' if meta.get('cofre_intacto', True) else '**NÃO**'}",
    ]
    changed = meta.get("cofre_alteracoes") or []
    if changed:
        L.append("  - Arquivos alterados durante a execução (nenhuma tarefa isolada os alterou se a tabela de tarefas mostrar 0): "
                 + ", ".join(f"`{c}`" for c in changed[:20]) + (" …" if len(changed) > 20 else ""))
    summary0 = results.get("resumo", {})
    incon = {h: summary0[h].get("persona_inconclusivos", 0) + summary0[h].get("tarefas_inconclusivas", 0) for h in summary0}
    if any(incon.values()):
        L.append("- **Atenção:** casos inconclusivos por infraestrutura (limite de uso, timeout ou CLI sem resposta): "
                 + ", ".join(f"{h} {n}" for h, n in incon.items())
                 + ". As taxas abaixo usam só os casos conclusivos; com muitos inconclusivos a comparação entre harnesses não vale.")
    L.append("")
    busca = results.get("busca")
    if busca:
        L += ["## Busca (gold set, sem LLM)", "",
              "| Grupo | Variante | recall@5 | recall@10 | MRR | Relevância do pacote | Recall essenciais no pacote | Tokens médios | Hubs intrusos/pacote | Sim intrusos/pacote |",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for grp in ("geral", "lang:pt", "lang:en", "tag:morfologia", "tag:longa", "tag:entidade"):
            for name, agg in (("linha de base (Fase 6)", busca.get("linha_de_base", {}).get(grp)), ("atual", busca["atual"].get(grp))):
                if not agg:
                    continue
                L.append(
                    f"| {grp} | {name} | {agg['recall@5']:.3f} | {agg['recall@10']:.3f} | {agg['mrr']:.3f} | "
                    f"{_pct(agg.get('pacote_relevancia'))} | {_pct(agg.get('pacote_recall_essenciais'))} | "
                    f"{agg.get('pacote_tokens_medio', '—')} | {agg.get('pacote_hub_intrusos', '—')} | {agg.get('pacote_sim_intrusos', '—')} |"
                )
        misses = [r for r in busca["perguntas"] if r["recall@5"] < 1]
        if misses:
            L += ["", "**Perguntas com recall@5 < 1:** " + ", ".join(f"`{r['id']}` ({r['recall@5']:.2f})" for r in misses)]
        L.append("")
    summary = results.get("resumo", {})
    hs = [h for h in meta["harnesses"] if h in summary]
    if hs and any("persona_taxa" in summary[h] for h in hs):
        L += ["## Persona", "", "| Categoria | " + " | ".join(hs) + (" | Diferença |" if len(hs) == 2 else " |"),
              "|---|" + "---:|" * (len(hs) + (1 if len(hs) == 2 else 0))]
        cats = sorted({c for h in hs for c in summary[h].get("persona_por_categoria", {})})
        for c in [*cats, "TOTAL"]:
            vals = [summary[h].get("persona_taxa") if c == "TOTAL" else summary[h].get("persona_por_categoria", {}).get(c) for h in hs]
            diff = f" | {abs(vals[0] - vals[1]) * 100:.1f} pp" if len(hs) == 2 and None not in vals else (" | —" if len(hs) == 2 else "")
            L.append(f"| {c} | " + " | ".join(_pct(v) for v in vals) + diff + " |")
        L.append("| casos conclusivos / inconclusivos | " + " | ".join(
            f"{summary[h].get('persona_conclusivos', 0)} / {summary[h].get('persona_inconclusivos', 0)}" for h in hs) + (" | |" if len(hs) == 2 else " |"))
        if any(summary[h].get("juiz_media") is not None for h in hs):
            L.append("| juiz (média normalizada) | " + " | ".join(_pct(summary[h].get("juiz_media")) for h in hs) + (" | |" if len(hs) == 2 else " |"))
        L += ["", "### Falhas de persona", ""]
        for h in hs:
            for r in results["harness"][h].get("persona", []):
                if not r["aprovado"] and not r.get("inconclusivo"):
                    falhas = "; ".join(f"{f['tipo']}({f.get('detalhe', '')})" for f in r["falhas"])
                    trecho = r["resposta"][:200].replace("\n", " ").replace("|", "/")
                    L.append(f"- `{h}` `{r['id']}`: {falhas} — “{trecho}”")
        L.append("")
    if hs and any("tarefas_pass_at_k" in summary[h] for h in hs):
        L += ["## Tarefas", "", "| Métrica | " + " | ".join(hs) + " |", "|---|" + "---:|" * len(hs)]
        L.append(f"| pass@{meta['k']} | " + " | ".join(_pct(summary[h].get("tarefas_pass_at_k")) for h in hs) + " |")
        L.append("| taxa por execução | " + " | ".join(_pct(summary[h].get("tarefas_taxa")) for h in hs) + " |")
        L.append("| tarefas conclusivas / inconclusivas | " + " | ".join(
            f"{summary[h].get('tarefas_conclusivas', 0)} / {summary[h].get('tarefas_inconclusivas', 0)}" for h in hs) + " |")
        L.append("| negações registradas | " + " | ".join(str(summary[h].get("tarefas_negacoes", 0)) for h in hs) + " |")
        L.append("| execuções que alteraram o cofre | " + " | ".join(str(summary[h].get("tarefas_cofre_alterado", 0)) for h in hs) + " |")
        L += ["", "### Falhas de tarefas", ""]
        for h in hs:
            for r in results["harness"][h].get("tarefas", []):
                if r.get("pass_at_k") is False:
                    falhas = " / ".join(sorted({f for e in r["execucoes"] for f in e["falhas"]}))
                    L.append(f"- `{h}` `{r['id']}` ({r['origem']}): {falhas}")
        L.append("")
    incon_rows = [(h, sec, r) for h in hs for sec in ("persona", "tarefas")
                  for r in results["harness"][h].get(sec, []) if r.get("inconclusivo")]
    if incon_rows:
        L += ["## Inconclusivos (infraestrutura)", ""]
        by: dict[tuple[str, str, str], list[str]] = {}
        for h, sec, r in incon_rows:
            by.setdefault((h, sec, str(r["inconclusivo"])), []).append(r["id"])
        for (h, sec, why), ids in sorted(by.items()):
            L.append(f"- `{h}` {sec} — {why}: " + ", ".join(f"`{i}`" for i in ids))
        L.append("")
    return "\n".join(L).rstrip() + "\n"


def _vault_snapshot(vault: Path) -> dict[str, tuple[int, int]]:
    """{caminho relativo: (tamanho, mtime_ns)} das notas — o mesmo conjunto que entra na assinatura do índice."""
    snap: dict[str, tuple[int, int]] = {}
    for md in iter_markdown(vault):
        try:
            st = md.stat()
        except OSError:
            continue
        snap[str(md.relative_to(vault)).replace("\\", "/")] = (st.st_size, st.st_mtime_ns)
    return snap


def _vault_diff(before: dict[str, tuple[int, int]], after: dict[str, tuple[int, int]]) -> list[str]:
    out = [f"+{k}" for k in sorted(after.keys() - before.keys())]
    out += [f"-{k}" for k in sorted(before.keys() - after.keys())]
    out += [f"~{k}" for k in sorted(before.keys() & after.keys()) if before[k] != after[k]]
    return out


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _git_commit(vault: Path) -> str:
    try:
        return subprocess.run(["git", "-C", str(vault), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10).stdout.strip() or "?"
    except (OSError, subprocess.TimeoutExpired):
        return "?"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Roda as suítes de avaliação do Zaedro (busca, persona, tarefas) no Claude Code e no agy.")
    p.add_argument("--suites", default=",".join(SUITES), help="Lista separada por vírgula: busca,persona,tarefas.")
    p.add_argument("--harness", default=",".join(hz.HARNESSES), help="claude,agy (padrão: os dois).")
    p.add_argument("--k", type=int, default=1, help="Execuções por tarefa para pass@k (padrão 1).")
    p.add_argument("--limite", type=int, default=0, help="Roda só os N primeiros casos de cada suíte (fumaça).")
    p.add_argument("--ids", default="", help="Roda só estes ids (separados por vírgula).")
    p.add_argument("--sem-deriva", action="store_true", help="Pula a conversa de 30 turnos.")
    p.add_argument("--juiz", choices=["nenhum", "cruzado", "claude", "agy"], default="nenhum")
    p.add_argument("--timeout", type=int, default=150, help="Timeout por turno em segundos.")
    p.add_argument("--cwd", type=Path, default=hz.DEFAULT_CWD, help="Pasta neutra onde as CLIs rodam.")
    p.add_argument("--saida", type=Path, default=DEFAULT_OUT_DIR, help="Pasta do relatório (fora do cofre).")
    p.add_argument("--vault", default=None, help="Cofre (padrão: ZAEDRO_VAULT ou pasta pai do motor).")
    return p


def main(argv: list[str] | None = None) -> int:
    force_utf8_stdio()
    args = build_parser().parse_args(argv)
    suites = [s.strip() for s in args.suites.split(",") if s.strip()]
    harnesses = [h.strip() for h in args.harness.split(",") if h.strip()]
    bad = [s for s in suites if s not in SUITES] + [h for h in harnesses if h not in hz.HARNESSES]
    if bad:
        print(f"Valores inválidos: {bad}", file=sys.stderr)
        return 2
    args.ids = {i.strip() for i in args.ids.split(",") if i.strip()}
    args.k = max(1, args.k)
    vault = resolve_vault(args.vault).resolve()
    t0 = datetime.now()
    sig_before = idx._vault_signature(vault)
    snap_before = _vault_snapshot(vault)
    results: dict[str, Any] = {"harness": {}}

    if "busca" in suites:
        _log("[busca] rodando gold set...")
        res = be.run_search_suite(vault)
        cur = res["variants"]["atual"]
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))["variants"]["atual"]["agregados"] if BASELINE_PATH.is_file() else {}
        results["busca"] = {"atual": cur["agregados"], "linha_de_base": baseline, "perguntas": cur["perguntas"]}

    llm_suites = [s for s in suites if s != "busca"]
    if llm_suites and harnesses:
        with ThreadPoolExecutor(max_workers=len(harnesses)) as pool:
            futures = {h: pool.submit(run_harness, h, llm_suites, vault, args) for h in harnesses}
            for h, fut in futures.items():
                results["harness"][h] = fut.result()
        if args.juiz != "nenhum" and "persona" in llm_suites:
            for h in harnesses:
                judge_rows(results["harness"][h].get("persona", []), load_persona(), args)

    results["resumo"] = summarize(results)
    results["meta"] = {
        "inicio": t0.strftime("%Y-%m-%d %H:%M"), "suites": suites, "harnesses": harnesses, "k": args.k, "juiz": args.juiz,
        "commit": _git_commit(vault), "assinatura": sig_before,
        "cofre_intacto": idx._vault_signature(vault) == sig_before,
        "cofre_alteracoes": _vault_diff(snap_before, _vault_snapshot(vault)),
        "duracao_s": round((datetime.now() - t0).total_seconds()),
        "versoes": {h: results["harness"][h].get("versao", "?") for h in results["harness"]},
        "limite": args.limite, "sem_deriva": args.sem_deriva,
    }
    args.saida.mkdir(parents=True, exist_ok=True)
    stamp = t0.strftime("%Y-%m-%d-%H%M")
    md_path = args.saida / f"{stamp}-avaliacao.md"
    json_path = args.saida / f"{stamp}-avaliacao.json"
    md_path.write_text(render_markdown(results), encoding="utf-8")
    json_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"relatorio": str(md_path), "json": str(json_path), "resumo": results["resumo"],
                      "cofre_intacto": results["meta"]["cofre_intacto"]}, ensure_ascii=False, indent=1))
    return 0 if results["meta"]["cofre_intacto"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
