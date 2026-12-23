"""Testes da Fase 6: índice SQLite FTS5 (`indice.py`), compilador de contexto (`compilador_contexto.py`)
e ferramentas `montar_contexto` / `buscar_notas` do servidor MCP `brain`."""
from __future__ import annotations

import fnmatch
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import compilador_contexto as cc  # noqa: E402
import indice as idx  # noqa: E402
import seed_vault as sv  # noqa: E402
import zaedro_brain as zb  # noqa: E402

TODAY = date(2026, 12, 19)
NOW = "2026-12-19T21:00-03:00"


# ============================== Fixtures e utilitários ==============================

@pytest.fixture(scope="module")
def base_vault(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Cofre semeado uma vez por módulo (seed + persona real + migração); cada teste recebe uma cópia."""
    v = tmp_path_factory.mktemp("fase6") / "vault"
    sv.seed_vault(vault=v, overwrite=True)
    dst_persona = v / "persona" / "core.md"
    dst_persona.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(zb.VAULT / "persona" / "core.md", dst_persona)
    zb.migrate_vault(v)
    return v


@pytest.fixture
def vault(base_vault: Path, tmp_path: Path) -> Path:
    v = tmp_path / "vault"
    shutil.copytree(base_vault, v, ignore=shutil.ignore_patterns(idx.INDEX_FILENAME, f"{idx.INDEX_FILENAME}*"))
    return v


def _add_note(
    vault: Path,
    folder: str,
    stem: str,
    body: str,
    *,
    note_type: str = "aprendizado",
    layer: str = "knowledge",
    weight: float = 0.5,
    confidence: float = 0.9,
    updated: str = "2026-12-18",
    valid_to: str = "",
    superseded_by: str = "",
) -> Path:
    path = vault / folder / f"{stem}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        "---\n"
        f"type: {note_type}\n"
        f"layer: {layer}\n"
        "status: ativo\n"
        f"weight: {weight}\n"
        f"confidence: {confidence}\n"
        f"updated: {updated}\n"
        "trust: user\n"
        "source: vault\n"
        f"valid_from: {updated}\n"
        f'valid_to: "{valid_to}"\n'
        f'superseded_by: "{superseded_by}"\n'
        "derived: false\n"
        "---\n"
        f"{body}\n"
    )
    path.write_text(text, encoding="utf-8")
    return path


def _utf8_env() -> dict[str, str]:
    """Ambiente que reproduz o console do Windows sem UTF-8 (o caso que quebrou o hook)."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env["PYTHONIOENCODING"] = "cp1252"
    env["PYTHONUTF8"] = "0"
    return env


# ============================== 1. Índice FTS5 ==============================

def test_index_file_is_ignored_by_git():
    patterns = [
        ln.strip()
        for ln in (zb.VAULT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    ]
    for name in (idx.INDEX_FILENAME, f".{idx.INDEX_FILENAME}.1234.tmp"):
        assert any(fnmatch.fnmatch(name, p) for p in patterns), f"{name} não está no .gitignore"


def test_index_uses_unicode61_remove_diacritics_2(vault: Path):
    db = idx.ensure_index(vault)
    conn = sqlite3.connect(str(db))
    try:
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'docs_fts'").fetchone()[0]
    finally:
        conn.close()
    assert "unicode61 remove_diacritics 2" in sql


def test_rebuild_indexes_every_note_whole_from_markdown_only(vault: Path):
    stats = idx.rebuild_index(vault)
    nodes = zb.load_graph(vault)
    assert stats["notes"] == len(nodes)
    assert stats["replaced"] is True
    conn = sqlite3.connect(stats["db_path"])
    try:
        stems = {r[0] for r in conn.execute("SELECT stem FROM docs WHERE kind = 'note'")}
        core_body = conn.execute("SELECT content FROM docs WHERE kind = 'note' AND stem = 'core'").fetchone()[0]
    finally:
        conn.close()
    assert stems == {n["stem"] for n in nodes}
    # Nota inteira, sem o frontmatter
    assert not core_body.startswith("---")
    assert "<identity>" in core_body and "<hard_rules>" in core_body


def test_long_notes_get_h2_h3_sections_with_context_header(vault: Path):
    db = idx.ensure_index(vault)
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        notes = conn.execute("SELECT stem, title, type, layer, token_count FROM docs WHERE kind = 'note'").fetchall()
        sections = conn.execute("SELECT stem, heading_path, content, token_count FROM docs WHERE kind = 'section'").fetchall()
    finally:
        conn.close()
    long_stems = {n["stem"] for n in notes if n["token_count"] > idx.LONG_NOTE_TOKEN_THRESHOLD}
    assert long_stems, "o cofre semeado deveria ter ao menos uma nota longa (persona)"
    assert {s["stem"] for s in sections} == long_stems  # nota curta não ganha seção
    by_stem = {n["stem"]: n for n in notes}
    for s in sections:
        n = by_stem[s["stem"]]
        header = f"[{n['title']} > {s['heading_path']}, tipo: {n['type']}, camada: {n['layer']}]"
        assert s["content"].startswith(header)
        body_tokens = idx.estimate_tokens(s["content"]) - idx.estimate_tokens(header)
        assert body_tokens <= idx.SECTION_TARGET_MAX_TOKENS + 5


def test_split_sections_slices_big_sections_and_merges_tiny_ones():
    big_para = ("Parágrafo longo sobre arquitetura hexagonal e portas. " * 12).strip()
    body = "\n".join([
        "Introdução curta.",
        "## Pequena A",
        "Linha curta.",
        "## Pequena B",
        "Outra linha curta.",
        "## Grande",
        *[f"{big_para}\n" for _ in range(6)],
        "### Detalhe",
        "Texto do detalhe.",
    ])
    secs = idx.split_markdown_sections(body, title="Nota", note_type="aprendizado", layer="knowledge")
    assert secs
    for s in secs:
        assert s["context_header"].startswith("Nota > ")
        text_only = s["content"].split("]\n", 1)[1]
        assert idx.estimate_tokens(text_only) <= idx.SECTION_TARGET_MAX_TOKENS
    paths = [s["heading_path"] for s in secs]
    assert any("(parte 2)" in p for p in paths), "seção grande deveria ser fatiada por parágrafo"
    assert any(" / " in p for p in paths), "seções curtas adjacentes deveriam ser agrupadas"
    assert any("Grande > Detalhe" in p for p in paths)


def test_split_sections_breaks_single_oversized_paragraph_by_lines_and_uses_xml_blocks():
    rules = "\n".join(f"- Regra {i}: texto da regra com contexto suficiente para pesar no orçamento." for i in range(60))
    body = f"<identity>\nSou o Zaedro.\n</identity>\n\n<hard_rules>\n{rules}\n</hard_rules>"
    secs = idx.split_markdown_sections(body, title="Persona", note_type="persona", layer="identity")
    rule_secs = [s for s in secs if s["heading_path"].startswith("hard_rules")]
    assert len(rule_secs) >= 2, "bloco sem linha em branco deveria ser fatiado por linhas"
    for s in rule_secs:
        assert s["context_header"].startswith("Persona > hard_rules")
        assert idx.estimate_tokens(s["content"].split("]\n", 1)[1]) <= idx.SECTION_TARGET_MAX_TOKENS
    assert any(s["heading_path"].startswith("identity") for s in secs)


def test_search_ignores_diacritics_and_matches_prefix(vault: Path):
    assert idx.search_bm25("decisao", vault, limit=50) == idx.search_bm25("decisão", vault, limit=50)
    hits = idx.search_bm25("candidatura", vault, limit=10)
    assert any(h["id"] == "Evidencia_Campanha_120_Candidaturas" for h in hits)  # candidatura* -> candidaturas


def test_query_builder_drops_pt_en_stopwords_and_falls_back():
    q = idx._build_fts_query("Quais são as regras de agregadores e senioridade?")
    assert q == '"regra"* OR "agregador"* OR "senioridade"*'
    # Só stopwords: mantém os termos originais em vez de devolver consulta vazia
    assert idx._build_fts_query("o que é isso")
    assert idx._build_fts_query("?!") == ""
    # Aspas e operadores do usuário nunca chegam crus ao FTS5
    assert idx._build_fts_query('java" OR 1 NEAR(x') == '"java"* OR "near"*'


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("regras", "regra"),
        ("agregadores", "agregador"),
        ("decisoes", "decis"),
        ("candidaturas", "candidatura"),
        ("analises", "analis"),
        ("senioridade", "senioridade"),  # singular: intacto
        ("ats", "ats"),  # curto demais para cortar
        ("acoes", "acoes"),  # radical ficaria com menos de 4 letras
    ],
)
def test_plural_folding_is_conservative(token: str, expected: str):
    assert idx._fold_plural(token) == expected


def test_natural_questions_find_the_specific_notes(vault: Path):
    hits = idx.search_bm25("quais são as regras de agregadores e senioridade?", vault, limit=15)
    ids = [h["id"] for h in hits]
    assert "Proibir_Agregadores_Jobgether" in ids
    assert "Regra_80_20_Senioridade" in ids  # só aparece com o plural reduzido ("regras" -> regra*)
    assert len(hits) == len({h["doc_id"] for h in hits})  # sem linhas repetidas
    # Pergunta sem nenhuma nota contendo todos os termos ainda devolve resultados (antes: AND vazio)
    stack_ids = [h["id"] for h in idx.search_bm25("o que fazer quando a vaga pede stack que não domino", vault, limit=5)]
    assert "Zero_Match_Stack" in stack_ids


def test_ensure_index_rebuilds_only_when_notes_change(vault: Path):
    db = idx.ensure_index(vault)
    mtime_before = db.stat().st_mtime_ns
    assert idx.ensure_index(vault) == db
    assert db.stat().st_mtime_ns == mtime_before  # nada mudou: não reconstrói

    assert idx.search_bm25("zorbalite", vault) == []
    _add_note(vault, "03_Aprendizados", "Nota_Zorbalite", "# Zorbalite\nTermo único zorbalite para teste.")
    hits = idx.search_bm25("zorbalite", vault)
    assert [h["id"] for h in hits][:1] == ["Nota_Zorbalite"]


def test_rebuild_is_deterministic(vault: Path):
    def snapshot() -> list[tuple]:
        stats = idx.rebuild_index(vault)
        conn = sqlite3.connect(stats["db_path"])
        try:
            docs = conn.execute(
                "SELECT stem, kind, section_index, heading_path, token_count, content FROM docs ORDER BY stem, kind, section_index"
            ).fetchall()
            edges = conn.execute("SELECT * FROM edges ORDER BY 1, 2, 3").fetchall()
        finally:
            conn.close()
        return docs + edges

    assert snapshot() == snapshot()


def test_expired_and_superseded_notes_are_filtered_by_default(vault: Path):
    _add_note(vault, "03_Aprendizados", "Regra_Quasar_Antiga", "# Quasar antiga\nquasar regra antiga", superseded_by="Regra_Quasar_Nova")
    _add_note(vault, "03_Aprendizados", "Regra_Quasar_Expirada", "# Quasar expirada\nquasar regra expirada", valid_to="2026-01-01")
    _add_note(vault, "03_Aprendizados", "Regra_Quasar_Nova", "# Quasar nova\nquasar regra vigente")
    default_ids = {h["id"] for h in idx.search_bm25("quasar", vault)}
    assert default_ids == {"Regra_Quasar_Nova"}
    all_ids = {h["id"] for h in idx.search_bm25("quasar", vault, include_expired=True, include_superseded=True)}
    assert all_ids == {"Regra_Quasar_Nova", "Regra_Quasar_Antiga", "Regra_Quasar_Expirada"}


def test_typed_edges_are_indexed_with_wikilink_fallback(vault: Path):
    db = idx.ensure_index(vault)
    conn = sqlite3.connect(str(db))
    try:
        rels = dict(conn.execute("SELECT relation, COUNT(*) FROM edges GROUP BY relation").fetchall())
        inhibits = conn.execute(
            "SELECT 1 FROM edges WHERE src_stem = 'Disparo_Massa_Cego' AND dst_stem = 'Campanha_Vagas_ATS' AND relation = 'inhibits'"
        ).fetchone()
    finally:
        conn.close()
    for rel in ("supports", "evidence_for", "causes", "inhibits", "wikilink"):
        assert rels.get(rel, 0) > 0, rel
    assert inhibits is not None


def test_locked_index_keeps_previous_file_instead_of_crashing(vault: Path, monkeypatch: pytest.MonkeyPatch):
    db = idx.ensure_index(vault)
    previous = db.read_bytes()

    def always_locked(src, dst):
        raise PermissionError(32, "arquivo em uso por outro processo")

    monkeypatch.setattr(idx.os, "replace", always_locked)
    monkeypatch.setattr(idx.time, "sleep", lambda _s: None)
    stats = idx.rebuild_index(vault)
    assert stats["replaced"] is False
    assert db.read_bytes() == previous
    assert not list(vault.glob(f".{idx.INDEX_FILENAME}.*.tmp")), "temporário deveria ser removido"

    # Sem índice anterior, o erro sobe (não há o que servir)
    db.unlink()
    with pytest.raises(PermissionError):
        idx.rebuild_index(vault)


def test_index_cli_prints_utf8_json_even_on_cp1252_console(vault: Path):
    p = subprocess.run(
        [sys.executable, str(HERE / "indice.py"), "--vault", str(vault), "search", "decisão", "--limit", "3"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=_utf8_env(),
        check=True,
        timeout=60,
    )
    hits = json.loads(p.stdout.decode("utf-8"))
    assert hits and all("id" in h for h in hits)


# ============================== 2. Compilador de contexto ==============================

VAULT_QUESTIONS = [
    "quais são as regras de agregadores e senioridade na campanha de emprego?",
    "o que fazer quando a vaga pede stack que não domino?",
    "quais evidências temos sobre referral e indicação?",
    "como o Kaedro usa Godot?",
    "qual é o seu tom de voz?",
]


def _compile(vault: Path, query: str, **kw):
    return cc.compile_context(query, vault, today=TODAY, now_iso=NOW, **kw)


def _parse_packet(packet_xml: str) -> ET.Element:
    """O pacote tem três irmãos no topo (<context_packet>, <now>, <task>); embrulha para validar o XML."""
    return ET.fromstring(f"<root>{packet_xml}</root>")


@pytest.mark.parametrize("question", VAULT_QUESTIONS)
def test_vault_questions_get_cited_packets_within_6k_tokens(vault: Path, question: str):
    res = _compile(vault, question)
    assert res["budget_tokens"] == 6000
    assert 0 < res["used_tokens"] <= 6000
    assert 1 <= res["documents_count"] <= 15
    cited = res["cited_notes"]
    assert len(cited) == res["documents_count"]
    assert len({c["id"] for c in cited}) == len(cited), "nota repetida (nota inteira + seção) no mesmo pacote"
    for c in cited:
        assert (vault / c["rel"]).is_file()
        assert f"<source>Zaedro_Brain/{c['rel']}</source>" in res["packet_xml"]


def test_packet_follows_section_4_3_layout(vault: Path):
    res = _compile(vault, VAULT_QUESTIONS[0], session_state="revisar vetos da campanha")
    root = _parse_packet(res["packet_xml"])
    assert [child.tag for child in root] == ["context_packet", "now", "task"]
    packet = root.find("context_packet")
    assert packet.get("budget_tokens") == "6000"
    tags = [child.tag for child in packet]
    # Dados primeiro: comunidades, documentos, conflitos e estado da sessão, nessa ordem
    assert tags == sorted(tags, key=["community_summary", "documents", "conflicts", "session_state"].index)
    assert tags.count("documents") == 1 and tags[-1] == "session_state"
    for doc in packet.find("documents"):
        meta = doc.find("metadata")
        for attr in ("type", "layer", "weight", "confidence", "updated", "retrieved_via"):
            assert meta.get(attr) is not None, attr
        assert doc.find("source").text.startswith("Zaedro_Brain/")
        assert doc.find("document_content").text.strip()
    assert packet.find("session_state").text == "revisar vetos da campanha"
    assert root.find("now").text == NOW
    task = root.find("task").text
    assert VAULT_QUESTIONS[0] in task and "<quotes>" in task  # pergunta por último, citar antes de responder


def _link_fixture(vault: Path) -> None:
    """Origem (casa a busca) -> supports -> Vizinho -> supports -> Distante; Inibidor -> inhibits -> Origem."""
    _add_note(vault, "03_Aprendizados", "Origem_Teste", "# Origem\nTermo único zorbax.\n\n## Relações\n- supports:: [[Vizinho_Teste]]")
    _add_note(vault, "03_Aprendizados", "Vizinho_Teste", "# Vizinho\nConteúdo do vizinho.\n\n## Relações\n- supports:: [[Distante_Teste]]")
    _add_note(vault, "03_Aprendizados", "Distante_Teste", "# Distante\nConteúdo a dois saltos.")
    _add_note(
        vault, "05_Restricoes", "Inibidor_Teste", "# Inibidor\nContra-evidência.\n\n## Relações\n- inhibits:: [[Origem_Teste]]",
        note_type="restricao", layer="inhibitory", weight=-0.9,
    )


def test_expansion_is_exactly_one_hop_and_inhibits_is_counter_evidence(vault: Path):
    _link_fixture(vault)
    res = _compile(vault, "zorbax")
    by_id = {c["id"]: c for c in res["cited_notes"]}
    assert by_id["Origem_Teste"]["retrieved_via"] == "bm25"
    assert by_id["Vizinho_Teste"]["retrieved_via"] == "link supports via [[Origem_Teste]]"
    assert "Distante_Teste" not in by_id, "a expansão é de 1 salto só"
    assert "Inibidor_Teste" not in by_id, "inhibits nunca entra misturado nos documentos"
    assert {"id": "Inibidor_Teste", "kind": "counter_evidence", "relation": "inhibits", "related_to": "Origem_Teste"} in res["conflicts"]
    conflict = _parse_packet(res["packet_xml"]).find("context_packet/conflicts/conflict")
    assert conflict.get("id") == "Inibidor_Teste" and conflict.get("kind") == "counter_evidence"


def test_superseded_notes_are_reported_and_expired_are_dropped(vault: Path):
    _add_note(vault, "03_Aprendizados", "Regra_Quasar_Antiga", "# Quasar antiga\nquasar regra antiga", superseded_by="Regra_Quasar_Nova")
    _add_note(vault, "03_Aprendizados", "Regra_Quasar_Expirada", "# Quasar expirada\nquasar regra expirada", valid_to="2026-01-01")
    _add_note(vault, "03_Aprendizados", "Regra_Quasar_Nova", "# Quasar nova\nquasar regra vigente")
    res = _compile(vault, "quasar")
    assert [c["id"] for c in res["cited_notes"]] == ["Regra_Quasar_Nova"]
    assert {"id": "Regra_Quasar_Antiga", "kind": "superseded", "relation": "superseded_by", "related_to": "Regra_Quasar_Nova"} in res["conflicts"]
    assert all(c["id"] != "Regra_Quasar_Expirada" for c in res["conflicts"])


def _cand(stem: str, *, weight=0.5, confidence=0.9, updated="2026-12-19", note_type="aprendizado", base=1.0) -> dict:
    return {
        "id": stem, "rel": f"03_Aprendizados/{stem}.md", "kind": "note", "type": note_type, "title": stem,
        "weight": weight, "confidence": confidence, "updated": updated, "valid_to": "", "superseded_by": "",
        "token_count": 50, "base_score": base,
    }


def test_ranking_multiplies_weight_confidence_and_recency():
    cands = [
        _cand("Fraca", weight=0.1),
        _cand("Forte", weight=1.0),
        _cand("Insegura", weight=1.0, confidence=0.3),
        _cand("Antiga", weight=1.0, updated="2025-01-01"),
    ]
    ranked, _ = cc.stage_rank_and_filter(cands, [], query="x", today=TODAY)
    order = [d["id"] for d in ranked]
    assert order[0] == "Forte"
    assert order.index("Forte") < order.index("Antiga") < order.index("Fraca")
    assert order.index("Forte") < order.index("Insegura")


def test_persona_is_attenuated_unless_the_question_is_about_persona():
    persona = _cand("core", note_type="persona")
    other = _cand("Outra", base=0.5)
    ranked, _ = cc.stage_rank_and_filter([persona, other], [], query="fluxo automático de vagas", today=TODAY)
    assert [d["id"] for d in ranked] == ["Outra", "core"]  # "tom" dentro de "automático" não conta
    ranked, _ = cc.stage_rank_and_filter([persona, other], [], query="qual é o seu tom de voz?", today=TODAY)
    assert [d["id"] for d in ranked] == ["core", "Outra"]


def test_budget_and_max_notes_are_respected(vault: Path):
    res = _compile(vault, VAULT_QUESTIONS[0], budget_tokens=1200, max_notes=3)
    assert res["used_tokens"] <= 1200
    assert res["documents_count"] <= 3


def test_final_budget_guard_handles_xml_escape_inflation(vault: Path):
    # Cada "<&>" vira "&lt;&amp;&gt;" no XML (3 -> 13 caracteres): o estágio 5 estima ~1/4 do que o pacote ocupa.
    # Notas curtas (< 450 tokens) para não serem fatiadas: o compilador preferiria a seção pequena com o termo.
    inflated = "<&>" * 140
    for i in range(15):
        _add_note(vault, "03_Aprendizados", f"Escape_Teste_{i:02d}", f"# Escape {i}\nhexalume\n{inflated}")
    budget = 2000

    # Sem a trava, o pacote estouraria: prova que o teste exercita o caminho certo
    db = idx.ensure_index(vault)
    scope = cc.stage_scope("hexalume", vault, db_path=db)
    seeds = cc.stage_bm25("hexalume", vault, scope, db_path=db)
    cands, confs = cc.stage_expand_links(seeds, scope, db_path=db)
    ranked, confs = cc.stage_rank_and_filter(cands, confs, query="hexalume", today=TODAY)
    budgeted = cc.stage_budget(ranked, scope["communities"], confs, "hexalume", budget_tokens=budget)
    _, used_without_guard = cc.stage_render_xml("hexalume", budgeted, now_iso=NOW)
    assert used_without_guard > budget

    res = _compile(vault, "hexalume", budget_tokens=budget)
    assert res["used_tokens"] <= budget
    assert 1 <= res["documents_count"] < len(budgeted["documents"])


def test_compiler_cli_prints_utf8_json_even_on_cp1252_console(vault: Path):
    p = subprocess.run(
        [sys.executable, str(HERE / "compilador_contexto.py"), "regras de agregadores", "--vault", str(vault), "--json"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=_utf8_env(),
        check=True,
        timeout=60,
    )
    res = json.loads(p.stdout.decode("utf-8"))
    assert res["cited_notes"] and res["used_tokens"] <= 6000


# ============================== 3. Servidor MCP `brain` ==============================

bs = pytest.importorskip("brain_server")


def test_tool_lists_stay_in_sync_across_server_hook_and_parity():
    import brain_hook as bh
    sys.path.insert(0, str(HERE / "paridade"))
    import rodar_paridade as rp

    assert "montar_contexto" in bs.TOOL_NAMES
    assert tuple(bh.BRAIN_TOOLS) == bs.TOOL_NAMES
    assert rp.KNOWN_BRAIN_TOOLS == frozenset(bs.TOOL_NAMES)


def test_montar_contexto_returns_packet_text_and_citations(vault: Path):
    r = bs.dispatch_tool("montar_contexto", {"query": VAULT_QUESTIONS[0]}, vault)
    assert not r.isError
    text = r.content[0].text
    assert text.startswith("<context_packet") and "</context_packet>" in text
    sc = r.structuredContent
    assert "packet_xml" not in sc, "o pacote vai só no texto, para não dobrar os tokens"
    assert 0 < sc["used_tokens"] <= 6000 and sc["cited_notes"]
    for c in sc["cited_notes"]:
        assert f"<source>Zaedro_Brain/{c['rel']}</source>" in text


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        ({}, "query"),
        ({"query": "x", "budget_tokens": 9000}, "budget_tokens"),
        ({"query": "x", "budget_tokens": "6000"}, "budget_tokens"),
        ({"query": "x", "max_notes": 0}, "max_notes"),
        ({"query": "x", "session_state": 3}, "session_state"),
    ],
)
def test_montar_contexto_validation_errors_are_correctable(vault: Path, args: dict, fragment: str):
    r = bs.dispatch_tool("montar_contexto", args, vault)
    assert r.isError
    assert fragment in r.structuredContent["message"]
    assert r.structuredContent["hint"]


def test_buscar_notas_uses_index_one_row_per_note(vault: Path):
    sc = bs.dispatch_tool("buscar_notas", {"query": "quais são as regras de agregadores?", "limit": 15}, vault).structuredContent
    ids = [r["id"] for r in sc["results"]]
    assert len(ids) == len(set(ids)), "nota e suas seções devem virar uma linha só"
    assert "Proibir_Agregadores_Jobgether" in ids
    assert all("\n" not in r["summary"] for r in sc["results"])
    # Nota longa: aponta a seção que casou
    persona = bs.dispatch_tool("buscar_notas", {"query": "hard_rules autonomia", "limit": 3}, vault).structuredContent
    core = next(r for r in persona["results"] if r["id"] == "core")
    assert core["matched_section"].startswith("hard_rules")


def test_buscar_notas_hides_superseded_by_default(vault: Path):
    _add_note(vault, "03_Aprendizados", "Regra_Quasar_Antiga", "# Quasar antiga\nquasar", superseded_by="Regra_Quasar_Nova")
    _add_note(vault, "03_Aprendizados", "Regra_Quasar_Nova", "# Quasar nova\nquasar")
    default_ids = {r["id"] for r in bs.dispatch_tool("buscar_notas", {"query": "quasar"}, vault).structuredContent["results"]}
    assert default_ids == {"Regra_Quasar_Nova"}
    all_ids = {
        r["id"]
        for r in bs.dispatch_tool("buscar_notas", {"query": "quasar", "include_expired": True}, vault).structuredContent["results"]
    }
    assert all_ids == {"Regra_Quasar_Nova", "Regra_Quasar_Antiga"}
