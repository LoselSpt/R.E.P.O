"""
Compilador de contexto do Zaedro Brain (Fase 6 — Memória e contexto).

Pipeline explícito em 6 estágios nomeados, nesta ordem:
  1. stage_scope           — filtros de tipo/camada e seleção de sumários de comunidade relevantes
  2. stage_bm25            — busca BM25 no índice SQLite FTS5 (`indice.py`)
  3. stage_expand_links    — expansão de 1 salto pelos links tipados (`supports`/`evidence_for`/`causes` positivos;
                             `inhibits` rotulado como contra-evidência)
  4. stage_rank_and_filter — ranking por weight × confidence × recência, filtrando `valid_to` e removendo
                             substituídas (`superseded_by`) e duplicatas
  5. stage_budget          — orçamento padrão de 6.000 tokens e 5 a 15 notas/seções
  6. stage_render_xml      — pacote XML padronizado (seção 4.3 do relatório) para Claude Code e Antigravity CLI

Sem embeddings nesta fase (BM25 puro + expansão por links tipados).
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import indice as idx  # noqa: E402
from vault_io import force_utf8_stdio, resolve_vault  # noqa: E402

DEFAULT_BUDGET_TOKENS = 6000
DEFAULT_MAX_NOTES = 15
DEFAULT_MIN_NOTES = 5
# Fase 7: o pacote só recebe documentos com score >= 25% do primeiro colocado (sempre pelo menos 3).
# Sem o corte, o estágio 5 completava o pacote até 15 notas e só 17% dos documentos eram relevantes.
DEFAULT_MIN_RELATIVE_SCORE = 0.25
DEFAULT_MIN_DOCS = 3

# Perguntas sobre a própria persona (aplicado ao texto sem acento). Palavra inteira: "tom" sozinho casaria
# com "automático" e "valores" com "valores salariais".
PERSONA_QUERY_RE = re.compile(
    r"\b(persona|personalidade|identidade|tom de voz|voz|autoidentificacao|quem e voce|quem voce e|seus valores)\b"
)

POSITIVE_EDGE_WEIGHTS = {
    "supports": 0.65,
    "evidence_for": 0.65,
    "causes": 0.60,
    "recalibrates": 0.40,
    "wikilink": 0.25,
}


def _xml_attr(val: Any) -> str:
    return xml_escape(str(val), {'"': "&quot;", "'": "&apos;"})


def _recency_factor(updated_str: str, today: date) -> float:
    """Decaimento suave por recência (sem zerar notas curadas antigas)."""
    if not updated_str:
        return 0.75
    try:
        dt = date.fromisoformat(updated_str[:10])
    except ValueError:
        return 0.75
    days = max(0, (today - dt).days)
    # 0 dias -> 1.0; 30 dias -> ~0.86; 180 dias -> ~0.40 (piso)
    return round(max(0.40, 0.995 ** days), 4)


def _fetch_note_row(conn: sqlite3.Connection, stem: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT
            doc_id, stem, rel, kind, section_index, heading_path,
            title, type, layer, status, trust, weight, confidence,
            updated, valid_from, valid_to, superseded_by, derived, tags,
            token_count, content
        FROM docs
        WHERE stem = ? AND kind = 'note'
        LIMIT 1
        """,
        (stem,),
    ).fetchone()
    if not row:
        return None
    return {
        "doc_id": int(row["doc_id"]),
        "id": row["stem"],
        "rel": row["rel"],
        "kind": row["kind"],
        "section_index": int(row["section_index"]),
        "heading_path": row["heading_path"],
        "title": row["title"],
        "type": row["type"],
        "layer": row["layer"],
        "status": row["status"],
        "trust": row["trust"],
        "weight": float(row["weight"]),
        "confidence": float(row["confidence"]),
        "updated": row["updated"],
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "superseded_by": row["superseded_by"],
        "derived": bool(row["derived"]),
        "tags": row["tags"].split() if row["tags"] else [],
        "token_count": int(row["token_count"]),
        "content": row["content"],
    }


# =============================================================================
# Estágio 1 — Escopo e sumários de comunidade
# =============================================================================

def stage_scope(
    query: str,
    vault: Path,
    *,
    db_path: Path,
    type_filter: str = "",
    layer_filter: str = "",
    max_communities: int = 2,
) -> dict[str, Any]:
    communities: list[dict[str, Any]] = []
    if not type_filter.strip() or type_filter.strip().lower() == "comunidade":
        hits = idx.search_bm25(
            query,
            vault=vault,
            db_path=db_path,
            type_filter="comunidade",
            kind="note",
            limit=max_communities,
        )
        for h in hits:
            # Resumo compacto da comunidade (primeiras ~12 linhas úteis, sem despejar toda a tabela)
            lines = [ln for ln in h["content"].splitlines() if ln.strip() and not ln.strip().startswith("```")]
            excerpt = "\n".join(lines[:14]).strip()
            communities.append({
                "id": h["id"],
                "rel": h["rel"],
                "title": h["title"],
                "excerpt": excerpt,
                "token_count": idx.estimate_tokens(excerpt),
            })
    return {
        "type_filter": type_filter.strip(),
        "layer_filter": layer_filter.strip(),
        "communities": communities,
    }


# =============================================================================
# Estágio 2 — Busca BM25 no índice FTS5
# =============================================================================

def stage_bm25(
    query: str,
    vault: Path,
    scope: dict[str, Any],
    *,
    db_path: Path,
    limit: int = 25,
) -> list[dict[str, Any]]:
    # Inclui expiradas/substituídas aqui apenas para que o estágio 4 filtre e rotule substituídas em <conflicts>
    hits = idx.search_bm25(
        query,
        vault=vault,
        db_path=db_path,
        type_filter=scope["type_filter"],
        layer_filter=scope["layer_filter"],
        kind="all",
        limit=limit,
        include_expired=True,
        include_superseded=True,
    )
    if not hits:
        return []
    max_bm25 = max(h["bm25"] for h in hits) or 1.0
    out: list[dict[str, Any]] = []
    for h in hits:
        item = dict(h)
        item["base_score"] = round(h["bm25"] / max_bm25, 4)
        item["retrieved_via"] = "bm25" if h["kind"] == "note" else f"bm25(section:{h['heading_path']})"
        out.append(item)
    return out


# =============================================================================
# Estágio 3 — Expansão de 1 salto pelos links tipados
# =============================================================================

def stage_expand_links(
    seeds: list[dict[str, Any]],
    scope: dict[str, Any],
    *,
    db_path: Path,
    max_seeds: int = 6,
    max_expanded: int = 12,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Expande 1 salto pelos links tipados:
    - supports, evidence_for, causes (e recalibrates/wikilink com peso menor): candidatos positivos;
    - inhibits: rotulados como contra-evidência em `conflicts` (nunca misturados em silêncio).
    """
    candidates = [dict(s) for s in seeds]
    conflicts: list[dict[str, Any]] = []
    seen_conflict_ids: set[tuple[str, str]] = set()
    expanded_count = 0

    seed_stems: list[tuple[str, float]] = []
    seen_seed_stems: set[str] = set()
    for s in seeds:
        if s["type"] == "comunidade":
            continue
        if s["id"] not in seen_seed_stems:
            seen_seed_stems.add(s["id"])
            seed_stems.append((s["id"], float(s.get("base_score", 0.5))))
        if len(seed_stems) >= max_seeds:
            break

    if not seed_stems:
        return candidates, conflicts

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        for seed_stem, seed_score in seed_stems:
            rows = conn.execute(
                """
                SELECT src_stem, dst_stem, relation FROM edges
                WHERE src_stem = ? OR dst_stem = ?
                ORDER BY
                    CASE relation
                        WHEN 'inhibits' THEN 0
                        WHEN 'supports' THEN 1
                        WHEN 'evidence_for' THEN 2
                        WHEN 'causes' THEN 3
                        WHEN 'recalibrates' THEN 4
                        ELSE 5
                    END,
                    src_stem ASC, dst_stem ASC
                """,
                (seed_stem, seed_stem),
            ).fetchall()

            for edge in rows:
                src, dst, rel = edge["src_stem"], edge["dst_stem"], edge["relation"]
                neighbor = dst if src == seed_stem else src
                note_row = _fetch_note_row(conn, neighbor)
                if not note_row:
                    continue
                if note_row["type"] in ("hub", "plano", "comunidade"):
                    continue

                if rel == "inhibits":
                    ckey = (neighbor, seed_stem)
                    if ckey not in seen_conflict_ids:
                        seen_conflict_ids.add(ckey)
                        conflicts.append({
                            "id": note_row["id"],
                            "rel": note_row["rel"],
                            "kind": "counter_evidence",
                            "relation": "inhibits",
                            "related_to": seed_stem,
                            "title": note_row["title"],
                            "weight": note_row["weight"],
                            "confidence": note_row["confidence"],
                            "updated": note_row["updated"],
                            "valid_to": note_row["valid_to"],
                            "excerpt": note_row["content"][:500].strip(),
                        })
                    continue

                if expanded_count >= max_expanded:
                    continue
                if scope["type_filter"] and note_row["type"].lower() != scope["type_filter"].lower():
                    continue
                if scope["layer_filter"] and note_row["layer"].lower() != scope["layer_filter"].lower():
                    continue

                edge_w = POSITIVE_EDGE_WEIGHTS.get(rel, 0.25)
                item = dict(note_row)
                item["base_score"] = round(seed_score * edge_w, 4)
                item["retrieved_via"] = f"link {rel} via [[{seed_stem}]]"
                candidates.append(item)
                expanded_count += 1
    finally:
        conn.close()

    return candidates, conflicts


# =============================================================================
# Estágio 4 — Ranking, filtragem temporal (valid_to), substituídas e deduplicação
# =============================================================================

def stage_rank_and_filter(
    candidates: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    *,
    query: str = "",
    today: date | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ref_day = today or date.today()
    clean_conflicts: list[dict[str, Any]] = []
    conflict_ids: set[str] = set()
    norm_query = idx._strip_accents(query)
    asks_persona = bool(PERSONA_QUERY_RE.search(norm_query))
    # Atenuação por tipo da Fase 7 (domínio, plano, simulação); persona segue a regra própria abaixo
    type_priors = {t: f for t, f in idx.type_priors_for(query).items() if t != "persona"}

    # Filtra conflitos expirados (valid_to preenchido)
    for c in conflicts:
        if c.get("valid_to"):
            continue
        if c["id"] not in conflict_ids:
            conflict_ids.add(c["id"])
            clean_conflicts.append(c)

    # Agrupa por stem para deduplicar e remover expiradas/substituídas/comunidades
    best_by_stem: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        if cand.get("type") == "comunidade":
            continue
        if cand.get("valid_to"):
            continue
        if cand.get("superseded_by"):
            if cand["id"] not in conflict_ids:
                conflict_ids.add(cand["id"])
                clean_conflicts.append({
                    "id": cand["id"],
                    "rel": cand["rel"],
                    "kind": "superseded",
                    "relation": "superseded_by",
                    "related_to": str(cand["superseded_by"]),
                    "title": cand["title"],
                    "weight": cand["weight"],
                    "confidence": cand["confidence"],
                    "updated": cand["updated"],
                    "excerpt": f"Nota substituída por {cand['superseded_by']} (removida dos documentos principais).",
                })
            continue
        # Não duplica uma contra-evidência de `inhibits` se ela veio apenas de expansão;
        # se veio diretamente por BM25, também pode ficar, mas notas em `conflicts` com kind=counter_evidence ficam lá.
        w_factor = 0.5 + min(1.0, abs(float(cand.get("weight", 0.5))))
        c_factor = max(0.1, min(1.0, float(cand.get("confidence", 0.8))))
        r_factor = _recency_factor(str(cand.get("updated", "")), ref_day)
        # Persona já vive no system prompt; atenua quando a pergunta não é sobre persona/identidade
        persona_factor = 0.30 if (cand.get("type") == "persona" and not asks_persona) else 1.0
        ctype = cand.get("type", "")
        type_factor = type_priors.get(ctype, 1.0)
        final_score = round(
            float(cand.get("base_score", 0.1)) * w_factor * c_factor * r_factor * persona_factor * type_factor,
            5,
        )

        scored = dict(cand)
        scored["final_score"] = final_score
        scored["recency"] = r_factor

        stem = scored["id"]
        prev = best_by_stem.get(stem)
        if prev is None:
            best_by_stem[stem] = scored
        else:
            # Para notas longas (> 450 tokens), prefere a seção se ela pontuou bem; evita duplicar nota+seção
            prev_is_long_note = prev["kind"] == "note" and prev["token_count"] > idx.LONG_NOTE_TOKEN_THRESHOLD
            cur_is_section = scored["kind"] == "section"
            if prev_is_long_note and cur_is_section:
                best_by_stem[stem] = scored
            elif scored["final_score"] > prev["final_score"] and not (
                prev["kind"] == "section" and scored["kind"] == "note" and scored["token_count"] > idx.LONG_NOTE_TOKEN_THRESHOLD
            ):
                best_by_stem[stem] = scored

    ranked = sorted(best_by_stem.values(), key=lambda d: (-d["final_score"], d["id"]))
    return ranked, clean_conflicts


# =============================================================================
# Estágio 5 — Orçamento de tokens (padrão 6.000 tokens, 5 a 15 notas)
# =============================================================================

def stage_budget(
    ranked_docs: list[dict[str, Any]],
    communities: list[dict[str, Any]],
    conflicts: list[dict[str, Any]],
    query: str,
    *,
    budget_tokens: int = DEFAULT_BUDGET_TOKENS,
    max_notes: int = DEFAULT_MAX_NOTES,
    session_state: str = "",
    min_relative_score: float = DEFAULT_MIN_RELATIVE_SCORE,
    min_docs: int = DEFAULT_MIN_DOCS,
) -> dict[str, Any]:
    budget_tokens = max(400, int(budget_tokens))
    max_notes = max(1, min(15, int(max_notes)))

    # Reserva fixa para envelope XML, <now> e <task>
    overhead_tokens = 160 + idx.estimate_tokens(query) + idx.estimate_tokens(session_state)
    remaining = max(100, budget_tokens - overhead_tokens)

    # 1. Comunidades (até 20% do orçamento)
    chosen_communities: list[dict[str, Any]] = []
    com_cap = int(budget_tokens * 0.20)
    com_used = 0
    for com in communities:
        t = com["token_count"] + 20
        if com_used + t <= com_cap and t <= remaining:
            chosen_communities.append(com)
            com_used += t
            remaining -= t

    # 2. Conflitos / contra-evidências (até 15% do orçamento)
    chosen_conflicts: list[dict[str, Any]] = []
    conf_cap = int(budget_tokens * 0.15)
    conf_used = 0
    for conf in conflicts:
        t = idx.estimate_tokens(conf["excerpt"]) + 30
        if conf_used + t <= conf_cap and t <= remaining:
            chosen_conflicts.append(conf)
            conf_used += t
            remaining -= t

    # 3. Documentos principais (até max_notes, respeitando estritamente o orçamento restante)
    chosen_docs: list[dict[str, Any]] = []
    top_score = float(ranked_docs[0].get("final_score", 0.0)) if ranked_docs else 0.0
    cutoff = top_score * max(0.0, float(min_relative_score))
    for doc in ranked_docs:
        if len(chosen_docs) >= max_notes:
            break
        # Corte relativo: depois do mínimo de documentos, para no primeiro abaixo do limiar (lista já ordenada)
        if len(chosen_docs) >= min_docs and float(doc.get("final_score", 0.0)) < cutoff:
            break
        doc_overhead = 55
        doc_tokens = doc["token_count"] + doc_overhead
        if doc_tokens <= remaining:
            chosen_docs.append(doc)
            remaining -= doc_tokens
        elif len(chosen_docs) < DEFAULT_MIN_NOTES and remaining >= 140:
            # Trunca de forma limpa apenas se ainda não atingiu o mínimo de notas
            avail_chars = max(200, (remaining - doc_overhead) * 4)
            trimmed = dict(doc)
            trimmed["content"] = doc["content"][:avail_chars].rstrip() + "\n[...truncado pelo orçamento]"
            trimmed["token_count"] = idx.estimate_tokens(trimmed["content"])
            chosen_docs.append(trimmed)
            remaining = max(0, remaining - (trimmed["token_count"] + doc_overhead))
            break

    return {
        "communities": chosen_communities,
        "documents": chosen_docs,
        "conflicts": chosen_conflicts,
        "budget_tokens": budget_tokens,
    }


# =============================================================================
# Estágio 6 — Serialização no pacote XML (seção 4.3 do relatório)
# =============================================================================

def stage_render_xml(
    query: str,
    budgeted: dict[str, Any],
    *,
    session_state: str = "",
    now_iso: str | None = None,
) -> tuple[str, int]:
    now_str = now_iso or datetime.now().astimezone().isoformat(timespec="minutes")
    budget_tokens = budgeted["budget_tokens"]
    docs = budgeted["documents"]
    coms = budgeted["communities"]
    confs = budgeted["conflicts"]

    lines: list[str] = [
        f'<context_packet budget_tokens="{budget_tokens}" documents_count="{len(docs)}">'
    ]

    for com in coms:
        lines.append(f'  <community_summary id="{_xml_attr(com["id"])}">')
        lines.append(xml_escape(com["excerpt"]))
        lines.append("  </community_summary>")

    lines.append("  <documents>")
    for i, doc in enumerate(docs, start=1):
        lines.append(f'    <document index="{i}">')
        lines.append(f"      <source>Zaedro_Brain/{xml_escape(doc['rel'])}</source>")
        lines.append(
            "      <metadata "
            f'type="{_xml_attr(doc["type"])}" '
            f'layer="{_xml_attr(doc["layer"])}" '
            f'weight="{doc["weight"]:.2f}" '
            f'confidence="{doc["confidence"]:.2f}" '
            f'updated="{_xml_attr(doc["updated"])}" '
            f'retrieved_via="{_xml_attr(doc["retrieved_via"])}"/>'
        )
        lines.append("      <document_content>")
        lines.append(xml_escape(doc["content"]))
        lines.append("      </document_content>")
        lines.append("    </document>")
    lines.append("  </documents>")

    if confs:
        lines.append("  <conflicts>")
        for c in confs:
            lines.append(
                f'    <conflict id="{_xml_attr(c["id"])}" '
                f'kind="{_xml_attr(c["kind"])}" '
                f'relation="{_xml_attr(c["relation"])}" '
                f'related_to="{_xml_attr(c["related_to"])}">'
            )
            lines.append(xml_escape(c["excerpt"]))
            lines.append("    </conflict>")
        lines.append("  </conflicts>")
    else:
        lines.append("  <conflicts/>")

    if session_state.strip():
        lines.append(f"  <session_state>{xml_escape(session_state.strip())}</session_state>")
    else:
        lines.append("  <session_state/>")

    lines.append("</context_packet>")
    lines.append(f"<now>{xml_escape(now_str)}</now>")
    lines.append(
        f"<task>Com base nas notas acima, responda: {xml_escape(query.strip())} "
        "Primeiro cite os trechos relevantes em &lt;quotes&gt;, depois responda.</task>"
    )

    xml_text = "\n".join(lines)
    used_tokens = idx.estimate_tokens(xml_text)
    return xml_text, used_tokens


# =============================================================================
# Entrypoint principal do compilador
# =============================================================================

def compile_context(
    query: str,
    vault: Path | None = None,
    *,
    db_path: Path | None = None,
    type_filter: str = "",
    layer_filter: str = "",
    budget_tokens: int = DEFAULT_BUDGET_TOKENS,
    max_notes: int = DEFAULT_MAX_NOTES,
    session_state: str = "",
    today: date | None = None,
    now_iso: str | None = None,
    min_relative_score: float = DEFAULT_MIN_RELATIVE_SCORE,
) -> dict[str, Any]:
    """Executa os 6 estágios do compilador de contexto e retorna pacote XML + metadados."""
    vault = resolve_vault(vault).resolve()
    target_db = idx.ensure_index(vault, db_path=db_path)

    # 1. Escopo
    scope = stage_scope(
        query,
        vault,
        db_path=target_db,
        type_filter=type_filter,
        layer_filter=layer_filter,
    )
    # 2. Busca BM25
    seeds = stage_bm25(query, vault, scope, db_path=target_db, limit=25)
    # 3. Expansão de 1 salto por links tipados
    candidates, raw_conflicts = stage_expand_links(seeds, scope, db_path=target_db)
    # 4. Ranking, valid_to, substituídas e deduplicação
    ranked_docs, conflicts = stage_rank_and_filter(candidates, raw_conflicts, query=query, today=today)
    # 5. Orçamento (padrão 6000 tokens, 5-15 notas)
    budgeted = stage_budget(
        ranked_docs,
        scope["communities"],
        conflicts,
        query,
        budget_tokens=budget_tokens,
        max_notes=max_notes,
        session_state=session_state,
        min_relative_score=min_relative_score,
    )
    # 6. Pacote XML
    packet_xml, used_tokens = stage_render_xml(
        query,
        budgeted,
        session_state=session_state,
        now_iso=now_iso,
    )
    # Trava final do orçamento: o escape XML (&amp;, &lt;) pode inflar o texto além da estimativa do estágio 5.
    # Remove o documento de menor ranking até o pacote caber.
    while used_tokens > budgeted["budget_tokens"] and budgeted["documents"]:
        budgeted["documents"].pop()
        packet_xml, used_tokens = stage_render_xml(
            query,
            budgeted,
            session_state=session_state,
            now_iso=now_iso,
        )

    return {
        "query": query,
        "budget_tokens": budgeted["budget_tokens"],
        "used_tokens": used_tokens,
        "documents_count": len(budgeted["documents"]),
        "cited_notes": [
            {
                "id": d["id"],
                "rel": d["rel"],
                "kind": d["kind"],
                "heading_path": d["heading_path"],
                "type": d["type"],
                "layer": d["layer"],
                "score": d["final_score"],
                "retrieved_via": d["retrieved_via"],
            }
            for d in budgeted["documents"]
        ],
        "community_summaries": [c["id"] for c in budgeted["communities"]],
        "conflicts": [
            {"id": c["id"], "kind": c["kind"], "relation": c["relation"], "related_to": c["related_to"]}
            for c in budgeted["conflicts"]
        ],
        "packet_xml": packet_xml,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Compilador de contexto XML do Zaedro Brain.")
    parser.add_argument("query", help="Pergunta ou tarefa para montar o pacote de contexto")
    parser.add_argument("--vault", default=None, help="Caminho do cofre Obsidian (ou env ZAEDRO_VAULT)")
    parser.add_argument("--type", dest="type_filter", default="")
    parser.add_argument("--layer", dest="layer_filter", default="")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET_TOKENS)
    parser.add_argument("--max-notes", type=int, default=DEFAULT_MAX_NOTES)
    parser.add_argument("--json", action="store_true", help="Imprime o resultado estruturado completo em JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    force_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    res = compile_context(
        args.query,
        vault=resolve_vault(args.vault),
        type_filter=args.type_filter,
        layer_filter=args.layer_filter,
        budget_tokens=args.budget,
        max_notes=args.max_notes,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(res["packet_xml"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
