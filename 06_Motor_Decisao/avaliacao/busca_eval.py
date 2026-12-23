"""
Avaliação da busca do Zaedro Brain (Fase 7, seção 4.7 do relatório).

Mede, sobre o gold set `gold_busca.json`:
- recall@5 e recall@10 das notas essenciais, na lista de notas devolvida pela busca BM25 (seções deduplicadas pela nota);
- MRR da primeira nota relevante (essencial ou útil);
- intrusão de notas-hub e simulações no top-5 que não são relevantes para a pergunta;
- relevância do pacote do compilador de contexto (fração de documentos relevantes, recall das essenciais e tokens).

Somente leitura no cofre: o índice FTS5 é construído num caminho temporário fora do cofre.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Iterable

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
if str(MOTOR_DIR) not in sys.path:
    sys.path.insert(0, str(MOTOR_DIR))

import compilador_contexto as cc  # noqa: E402
import indice as idx  # noqa: E402

DEFAULT_GOLD_PATH = HERE / "gold_busca.json"
# Tipos que agregam links de muitas notas: casam termos de qualquer pergunta sem responder a ela.
HUB_TYPES = frozenset({"hub", "plano", "comunidade", "dominio"})
SIM_TYPES = frozenset({"simulacao"})
K_VALUES = (5, 10)


# =============================================================================
# Gold set
# =============================================================================

def load_gold(path: Path = DEFAULT_GOLD_PATH) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    questions = data.get("questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError(f"Gold set sem perguntas: {path}")
    seen: set[str] = set()
    for q in questions:
        for key in ("id", "lang", "query", "essenciais"):
            if key not in q:
                raise ValueError(f"Pergunta sem '{key}': {q}")
        if q["id"] in seen:
            raise ValueError(f"id duplicado no gold set: {q['id']}")
        seen.add(q["id"])
        if not q["essenciais"]:
            raise ValueError(f"Pergunta sem nota essencial: {q['id']}")
        q.setdefault("uteis", [])
        q.setdefault("tags", [])
    return questions


def missing_notes(questions: Iterable[dict[str, Any]], vault: Path) -> list[tuple[str, str]]:
    """Notas citadas no gold set que não existem no cofre (pares id_pergunta, stem)."""
    stems = {p.stem for p in idx.iter_markdown(Path(vault))}
    out: list[tuple[str, str]] = []
    for q in questions:
        for s in [*q["essenciais"], *q["uteis"]]:
            if s not in stems:
                out.append((q["id"], s))
    return out


# =============================================================================
# Métricas puras
# =============================================================================

def dedup_stems(results: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Mantém a primeira ocorrência de cada nota (a busca devolve nota inteira e seções)."""
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for r in results:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        out.append(r)
    return out


def recall_at_k(ranking: list[str], essenciais: Iterable[str], k: int) -> float:
    ess = set(essenciais)
    if not ess:
        return 1.0
    return len(ess & set(ranking[:k])) / len(ess)


def reciprocal_rank(ranking: list[str], relevant: Iterable[str]) -> float:
    rel = set(relevant)
    for i, stem in enumerate(ranking, start=1):
        if stem in rel:
            return 1.0 / i
    return 0.0


def intruders(top: list[dict[str, Any]], relevant: set[str], types: frozenset[str]) -> list[str]:
    return [d["id"] for d in top if d.get("type") in types and d["id"] not in relevant]


# =============================================================================
# Execução
# =============================================================================

SearchFn = Callable[[str], list[dict[str, Any]]]
CompileFn = Callable[[str], dict[str, Any]]


def make_search_fn(vault: Path, db_path: Path, **search_kwargs: Any) -> SearchFn:
    def _search(query: str) -> list[dict[str, Any]]:
        return idx.search_bm25(query, vault=vault, db_path=db_path, kind="all", limit=40, **search_kwargs)
    return _search


def make_compile_fn(vault: Path, db_path: Path, **compile_kwargs: Any) -> CompileFn:
    def _compile(query: str) -> dict[str, Any]:
        return cc.compile_context(query, vault=vault, db_path=db_path, now_iso="2026-01-01T00:00", **compile_kwargs)
    return _compile


def evaluate_question(q: dict[str, Any], search_fn: SearchFn, compile_fn: CompileFn | None) -> dict[str, Any]:
    ranked = dedup_stems(search_fn(q["query"]))
    ranking = [d["id"] for d in ranked]
    relevant = set(q["essenciais"]) | set(q["uteis"])
    top5 = ranked[:5]
    row: dict[str, Any] = {
        "id": q["id"],
        "lang": q["lang"],
        "tags": q["tags"],
        "query": q["query"],
        "top5": ranking[:5],
        "mrr": round(reciprocal_rank(ranking, relevant), 4),
        "hub_intrusos_top5": intruders(top5, relevant, HUB_TYPES),
        "sim_intrusos_top5": intruders(top5, relevant, SIM_TYPES),
    }
    for k in K_VALUES:
        row[f"recall@{k}"] = round(recall_at_k(ranking, q["essenciais"], k), 4)
    if compile_fn is not None:
        packet = compile_fn(q["query"])
        cited = [c["id"] for c in packet["cited_notes"]]
        cited_types = {c["id"]: c["type"] for c in packet["cited_notes"]}
        n = len(cited)
        row["pacote"] = {
            "docs": n,
            "tokens": packet["used_tokens"],
            "relevancia": round(sum(1 for s in cited if s in relevant) / n, 4) if n else 0.0,
            "recall_essenciais": round(recall_at_k(cited, q["essenciais"], len(cited) or 1), 4),
            "hub_intrusos": [s for s in cited if cited_types[s] in HUB_TYPES and s not in relevant],
            "sim_intrusos": [s for s in cited if cited_types[s] in SIM_TYPES and s not in relevant],
        }
    return row


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"n": 0}
    agg: dict[str, Any] = {"n": len(rows)}
    for k in K_VALUES:
        agg[f"recall@{k}"] = round(mean(r[f"recall@{k}"] for r in rows), 4)
    agg["mrr"] = round(mean(r["mrr"] for r in rows), 4)
    agg["hub_intrusao_top5"] = round(mean(len(r["hub_intrusos_top5"]) for r in rows), 3)
    agg["sim_intrusao_top5"] = round(mean(len(r["sim_intrusos_top5"]) for r in rows), 3)
    packets = [r["pacote"] for r in rows if "pacote" in r]
    if packets:
        agg["pacote_relevancia"] = round(mean(p["relevancia"] for p in packets), 4)
        agg["pacote_recall_essenciais"] = round(mean(p["recall_essenciais"] for p in packets), 4)
        agg["pacote_tokens_medio"] = round(mean(p["tokens"] for p in packets), 1)
        agg["pacote_tokens_max"] = max(p["tokens"] for p in packets)
        agg["pacote_hub_intrusos"] = round(mean(len(p["hub_intrusos"]) for p in packets), 3)
        agg["pacote_sim_intrusos"] = round(mean(len(p["sim_intrusos"]) for p in packets), 3)
    return agg


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[str, Any] = {"geral": _aggregate(rows)}
    for lang in sorted({r["lang"] for r in rows}):
        groups[f"lang:{lang}"] = _aggregate([r for r in rows if r["lang"] == lang])
    for tag in sorted({t for r in rows for t in r["tags"]}):
        groups[f"tag:{tag}"] = _aggregate([r for r in rows if tag in r["tags"]])
    return groups


# Variantes comparadas no relatório: cada melhoria da Fase 7 ligada separadamente sobre o índice atual.
FASE7_VARIANTS: dict[str, dict[str, Any]] = {
    "bm25_indice_limpo": {"search": {"expand_morph": False, "glossary": False}, "compile": None},
    "bm25_morfologia": {"search": {"expand_morph": True, "glossary": False}, "compile": None},
    "bm25_morfologia_glossario": {"search": {"expand_morph": True, "glossary": True}, "compile": {}},
    "pacote_corte_0.15": {"search": {}, "compile": {"min_relative_score": 0.15}},
    "pacote_corte_0.35": {"search": {}, "compile": {"min_relative_score": 0.35}},
    "pacote_sem_corte": {"search": {}, "compile": {"min_relative_score": 0.0}},
}


def run_search_suite(
    vault: Path,
    *,
    gold_path: Path = DEFAULT_GOLD_PATH,
    db_path: Path | None = None,
    with_packets: bool = True,
    variants: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Roda o gold set em cada variante e devolve linhas + agregados.

    Cada variante é `{"search": kwargs de search_bm25, "compile": kwargs de compile_context ou None}`.
    O compilador usa a busca padrão; com `compile` ausente, o pacote não é medido.
    """
    vault = Path(vault).resolve()
    questions = load_gold(gold_path)
    missing = missing_notes(questions, vault)
    if missing:
        raise ValueError(f"Gold set cita notas inexistentes no cofre: {missing[:10]}")
    variants = variants or {"atual": {"search": {}, "compile": {}}}
    with tempfile.TemporaryDirectory(prefix="zaedro_eval_") as tmp:
        target_db = Path(db_path) if db_path else Path(tmp) / "indice_eval.sqlite"
        idx.rebuild_index(vault, db_path=target_db)
        out: dict[str, Any] = {"variants": {}}
        for name, spec in variants.items():
            search_fn = make_search_fn(vault, target_db, **(spec.get("search") or {}))
            compile_kwargs = spec.get("compile")
            compile_fn = make_compile_fn(vault, target_db, **compile_kwargs) if (with_packets and compile_kwargs is not None) else None
            rows = [evaluate_question(q, search_fn, compile_fn) for q in questions]
            out["variants"][name] = {"spec": spec, "agregados": aggregate(rows), "perguntas": rows}
        out["n_perguntas"] = len(questions)
        out["vault_signature"] = idx._vault_signature(vault)
    return out
