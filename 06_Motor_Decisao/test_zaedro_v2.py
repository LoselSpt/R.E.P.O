"""Testes do Zaedro Brain v2: escrita atômica, YAML plano, Hard Veto x L2/Platt, propensão,
métricas de calibração em dataset sintético, --explain-graph, Typed Links, Comunidades e auto-sync do Canvas."""
import json
import math
import os
import random
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import build_canvas as bc
import seed_vault as sv
import vault_io as vio
import zaedro_brain as zb

HERE = Path(__file__).parent


# ============================== Fixtures & helpers ==============================

@pytest.fixture
def vault(tmp_path: Path) -> Path:
    """Cofre temporário semeado com os 45 nós factuais (inclui Kaedro)."""
    d = tmp_path / "vault_v2"
    d.mkdir()
    sv.seed_vault(vault=d, overwrite=True)
    return d


@pytest.fixture
def tmp_dir(tmp_path: Path) -> Path:
    d = tmp_path / "io"
    d.mkdir()
    return d


def _job(**kw):
    base = dict(company="EmpresaX", title="Dev Backend Jr", match=88.0, seniority="junior", hours=12.0,
                referral=False, aggregator=False, local_uberlandia=False, english_fluent_required=False,
                prompt_injection=False, projects="", slug=None, no_save=False, ts_seed=None)
    base.update(kw)
    return SimpleNamespace(**base)


TRUE_COEF = {"match_norm": 4.0, "recent_25h": 1.5, "stale_7d": -1.5, "referral": 2.0,
             "seniority_target": 1.0, "local_uberlandia": 1.0, "portfolio_strength": 1.5}


def synthetic_dataset(n: int = 100, seed: int = 7):
    """Dataset sintético reprodutível no schema v2 com rótulos de uma logística verdadeira conhecida."""
    rng = random.Random(seed)
    X, y = [], []
    for _ in range(n):
        age = rng.choice(["recent", "week", "stale"])
        sen = rng.choice(["target", "target", "pleno"])
        row = {
            "match_norm": round(rng.random(), 4),
            "recent_25h": 1.0 if age == "recent" else 0.0,
            "recent_7d": 1.0 if age == "week" else 0.0,
            "stale_7d": 1.0 if age == "stale" else 0.0,
            "referral": 1.0 if rng.random() < 0.25 else 0.0,
            "seniority_target": 1.0 if sen == "target" else 0.0,
            "seniority_pleno": 1.0 if sen == "pleno" else 0.0,
            "local_uberlandia": 1.0 if rng.random() < 0.2 else 0.0,
            "portfolio_strength": round(rng.random(), 4),
        }
        z = -4.0 + sum(TRUE_COEF.get(k, 0.0) * v for k, v in row.items())
        y.append(1 if rng.random() < 1 / (1 + math.exp(-z)) else 0)
        X.append([row[k] for k in zb.FEATURE_NAMES])
    return X, y


def write_labeled_feedbacks(vault: Path, n: int = 100, seed: int = 7) -> None:
    X, y = synthetic_dataset(n, seed)
    rng = random.Random(seed + 1)
    for i, (fv, label) in enumerate(zip(X, y)):
        fields = {"type": "feedback", "layer": "feedback", "status": "registrado",
                  "outcome": "entrevista" if label else "sem_resposta", "label": label,
                  "trust": "user",
                  "weight": 0.667 if label else -0.2, "confidence": 1.0,
                  "propensity": round(rng.uniform(0.3, 1.0), 3), "feature_schema": "v2", "updated": "2026-12-18"}
        text = "\n".join(vio.frontmatter_lines(fields, {"feature_vector": fv, "tags": ["feedback"]}))
        vio.write_note(vault / "08_Feedback" / f"FB_Sint_{i:03d}.md", text + f"\n# Feedback — Sintético {i:03d}\n")


# ============================== Escrita atômica ==============================

def test_atomic_write_preserves_crlf_and_lf_and_leaves_no_temp(tmp_dir: Path):
    crlf = tmp_dir / "crlf.md"
    crlf.write_bytes(b"---\r\ntype: nota\r\n---\r\n# A\r\n")
    vio.atomic_write_text(crlf, "---\ntype: nota\nweight: 0.5\n---\n# A\n")
    raw = crlf.read_bytes()
    assert b"\r\n" in raw and raw.replace(b"\r\n", b"").count(b"\n") == 0

    lf = tmp_dir / "lf.md"
    lf.write_bytes(b"---\ntype: nota\n---\n")
    vio.atomic_write_text(lf, "---\r\ntype: nota\r\n---\r\n# B\r\n")
    assert b"\r" not in lf.read_bytes()

    new = tmp_dir / "novo.md"
    vio.atomic_write_text(new, "linha\n")
    assert new.read_bytes() == b"linha\n"  # sem tradução implícita \n -> \r\n do Windows
    assert [p.name for p in tmp_dir.iterdir() if p.suffix == ".tmp"] == []


def test_atomic_write_failure_keeps_original_and_cleans_temp(tmp_dir: Path, monkeypatch):
    target = tmp_dir / "nota.md"
    target.write_text("ORIGINAL\n", encoding="utf-8")

    def boom(src, dst):
        raise OSError("disco cheio simulado")

    monkeypatch.setattr(vio.os, "replace", boom)
    with pytest.raises(OSError):
        vio.atomic_write_text(target, "NOVO CONTEUDO\n")
    assert target.read_text(encoding="utf-8") == "ORIGINAL\n"
    assert list(tmp_dir.glob("*.tmp")) == []


def test_recalibrate_and_dashboard_use_atomic_replace(vault: Path, monkeypatch):
    calls = []
    real_replace = os.replace

    def spy(src, dst):
        calls.append(Path(dst).name)
        return real_replace(src, dst)

    monkeypatch.setattr(vio.os, "replace", spy)
    zb.recalibrate_node(vault / "03_Aprendizados" / "Timing_Primeiras_24h.md", "entrevista")
    zb.sync_dashboard(zb.load_graph(vault), vault=vault)
    assert "Timing_Primeiras_24h.md" in calls
    assert zb.DASHBOARD_NAME in calls
    assert bc.CANVAS_FILENAME in calls


def test_recalibrate_preserves_crlf_file(vault: Path):
    p = vault / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    zb.recalibrate_node(p, "oferta")
    raw = p.read_bytes()
    assert raw.replace(b"\r\n", b"").count(b"\n") == 0


# ============================== YAML plano (Obsidian Properties) ==============================

def test_flat_yaml_validator_accepts_valid_and_rejects_violations():
    ok = '---\ntype: feedback\nweight: 0.85\nconfidence: 1.0\npropensity: 0.42\nsimulation: "[[Sim_X]]"\ntags:\n  - feedback\n---\n# x\n'
    assert vio.validate_flat_frontmatter(ok) == []

    bad_cases = {
        "aninhado": "---\nmeta:\n  weight: 0.5\n---\n",
        "wikilink_sem_aspas": "---\nsimulation: [[Sim_X]]\n---\n",
        "peso_entre_aspas": '---\nweight: "0.85"\n---\n',
        "propensao_texto": "---\npropensity: alta\n---\n",
        "lista_inline": "---\ntags: [a, b]\n---\n",
        "mapa_inline": "---\nmeta: {a: 1}\n---\n",
        "lista_de_objetos": "---\nitens:\n  - nome: a\n---\n",
        "sem_frontmatter": "# Nota\n",
    }
    for name, text in bad_cases.items():
        assert vio.validate_flat_frontmatter(text), f"Violação não detectada: {name}"


def test_write_note_refuses_non_flat_yaml(tmp_dir: Path):
    with pytest.raises(ValueError):
        vio.write_note(tmp_dir / "x.md", "---\nweight: '0.9'\n---\n# x\n")
    assert not (tmp_dir / "x.md").exists()


def test_generated_notes_are_flat_yaml(vault: Path):
    zb.main(["--vault", str(vault), "evaluate-job", "--company", "Acme", "--title", "Dev Jr", "--match", "90",
             "--seniority", "junior", "--hours", "10", "--slug", "Sim_Flat"])
    zb.main(["--vault", str(vault), "log-feedback", "--company", "Acme", "--title", "Dev Jr", "--outcome",
             "entrevista", "--reason", "ok", "--neurons", "Timing_Primeiras_24h", "--simulation", "Sim_Flat",
             "--slug", "FB_Flat"])
    zb.main(["--vault", str(vault), "log-decision", "--slug", "Dec_Flat", "--title", "Teste", "--reason", "r"])
    for md in vault.rglob("*.md"):
        assert vio.validate_flat_frontmatter(md.read_text(encoding="utf-8")) == [], md.name
    fb = (vault / "08_Feedback" / "FB_Flat.md").read_text(encoding="utf-8")
    assert 'simulation: "[[Sim_Flat]]"' in fb
    assert re.search(r"^propensity: [0-9.]+$", fb, flags=re.M)


def test_real_vault_all_notes_are_flat_obsidian_properties():
    violations = {}
    for md in vio.iter_markdown(zb.VAULT):
        errs = vio.validate_flat_frontmatter(md.read_text(encoding="utf-8"))
        if errs:
            violations[md.name] = errs
    assert violations == {}


# ============================== Typed Links ==============================

def test_typed_links_rules_and_idempotency():
    types = {"Apr": "aprendizado", "Dec": "decisao", "Sk": "skill", "Dom": "dominio"}
    text = "---\ntype: evidencia\nlayer: evidence\n---\n# E\n\n## Sustenta\n- [[Apr]]\n- [[Dec]]\n"
    once = vio.apply_typed_links(text, types)
    assert "- evidence_for:: [[Apr]]" in once and "- evidence_for:: [[Dec]]" in once
    assert vio.apply_typed_links(once, types) == once

    assert vio.relation_for("restricao", "decisao") == "causes"
    assert vio.relation_for("restricao", "skill") == "inhibits"
    assert vio.relation_for("aprendizado", "decisao") == "supports"
    assert vio.relation_for("feedback", "aprendizado") == "recalibrates"
    assert vio.relation_for("decisao", "aprendizado") is None  # "Baseada em" não inverte direção


def test_seed_writes_dataview_typed_links_with_valid_targets(vault: Path):
    stems = {p.stem for p in vault.rglob("*.md")}
    found = 0
    for md in vault.rglob("*.md"):
        for rel, target in re.findall(r"^- (\w+):: \[\[([^\]]+)\]\]$", md.read_text(encoding="utf-8"), flags=re.M):
            assert rel in vio.TYPED_RELATIONS
            assert target in stems
            found += 1
    assert found >= 60
    rest = (vault / "05_Restricoes" / "Disparo_Massa_Cego.md").read_text(encoding="utf-8")
    assert "- causes:: [[Proibir_Agregadores_Jobgether]]" in rest
    assert "- inhibits:: [[Campanha_Vagas_ATS]]" in rest


def test_seed_no_overwrite_preserves_weights_and_adds_kaedro(vault: Path):
    timing = vault / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    zb.recalibrate_node(timing, "recusa", learning_rate=0.3)
    w = zb.parse_frontmatter(timing.read_text(encoding="utf-8"))["weight"]
    (vault / "01_Dominios" / "Game_Dev_Godot.md").unlink()
    res = sv.seed_vault(vault=vault, overwrite=False)
    assert res["created"] == 1
    assert zb.parse_frontmatter(timing.read_text(encoding="utf-8"))["weight"] == pytest.approx(w)
    assert (vault / "01_Dominios" / "Game_Dev_Godot.md").exists()


# ============================== Camada 1 (Hard Veto) x Camada 2 (score) ==============================

def test_hard_vetos_are_deterministic_and_independent_of_weights(vault: Path):
    cases = {
        "aggregator": ("Proibir_Agregadores_Jobgether", _job(aggregator=True)),
        "match": ("Zero_Match_Stack", _job(match=70)),
        "senior": ("Regra_80_20_Senioridade", _job(seniority="senior")),
        "english": ("Zero_Match_Stack", _job(english_fluent_required=True)),
        "injection": ("Prompt_Injection_CV", _job(prompt_injection=True)),
    }
    for name, (neuron, args) in cases.items():
        assert [v["neuron"] for v in zb.detect_hard_vetos(args)] == [neuron], name
        # Sem nenhum nó no grafo (sem pesos) o veto continua idêntico
        assert zb.evaluate_job(args, [])["verdict"] == "VETAR", name

    # Inverter o sinal dos neurônios de veto no YAML não desliga a Camada 1
    for stem in ("Zero_Match_Stack", "Prompt_Injection_CV"):
        p = next(vault.rglob(f"{stem}.md"))
        vio.atomic_write_text(p, zb.update_frontmatter_fields(p.read_text(encoding="utf-8"), {"weight": 1.0}))
    nodes = zb.load_graph(vault)
    assert zb.evaluate_job(_job(match=70), nodes)["verdict"] == "VETAR"
    assert zb.evaluate_job(_job(prompt_injection=True), nodes)["verdict"] == "VETAR"


def test_veto_flags_never_enter_feature_vector_or_score(vault: Path):
    nodes = zb.load_graph(vault)
    clean = zb.evaluate_job(_job(match=90), nodes)
    flagged = zb.evaluate_job(_job(match=90, aggregator=True, english_fluent_required=True, prompt_injection=True), nodes)
    assert clean["feature_vector"] == flagged["feature_vector"]
    assert clean["heuristic_score"] == flagged["heuristic_score"]  # vetos não contaminam a Camada 2
    assert flagged["verdict"] == "VETAR" and flagged["score"] <= zb.VETO_SCORE_CAP
    assert len(zb.FEATURE_NAMES) == len(clean["feature_vector"])
    assert not any(k in zb.FEATURE_NAMES for k in ("aggregator", "prompt_injection", "english_fluent_required"))


def test_l2_platt_engine_scores_but_cannot_override_hard_veto(vault: Path):
    write_labeled_feedbacks(vault, n=100)
    nodes = zb.load_graph(vault)
    good = zb.evaluate_job(_job(match=98, referral=True, local_uberlandia=True, hours=5,
                                projects="Projeto_AgroTracer,Projeto_Aura_Clinic,Projeto_HealthWay"), nodes)
    assert good["engine"] == "l2_platt"
    assert good["labeled_feedback"] == 100
    assert good["verdict"] == "APROVAR"
    assert good["model_report"]["calibration"] == "sigmoid"

    vetoed = zb.evaluate_job(_job(match=98, referral=True, local_uberlandia=True, hours=5, aggregator=True,
                                  projects="Projeto_AgroTracer,Projeto_Aura_Clinic,Projeto_HealthWay"), nodes)
    assert vetoed["engine"] == "l2_platt"
    assert vetoed["feature_vector"] == good["feature_vector"]
    assert vetoed["verdict"] == "VETAR" and vetoed["score"] <= zb.VETO_SCORE_CAP


def test_below_30_labeled_uses_heuristic_thompson_sampling(vault: Path):
    write_labeled_feedbacks(vault, n=29)
    res = zb.evaluate_job(_job(), zb.load_graph(vault))
    assert res["engine"] == "heuristic_ts"
    assert res["labeled_feedback"] == 29


# ============================== Propensão (anti-viés de seleção) ==============================

def test_propensity_is_recorded_and_reproducible(vault: Path):
    nodes = zb.load_graph(vault)
    # Vaga perto da fronteira de 65%: Thompson Sampling gera propensão < 1
    border = _job(match=80, seniority="pleno", hours=100, referral=True, ts_seed=123)
    r1 = zb.evaluate_job(border, nodes)
    r2 = zb.evaluate_job(border, nodes)
    assert r1["propensity"] == r2["propensity"] and r1["sampled_score"] == r2["sampled_score"]
    assert 0.0 < r1["propensity"] < 1.0
    assert abs(r1["heuristic_score"] - zb.APPROVE_THRESHOLD) < 25

    zb.main(["--vault", str(vault), "evaluate-job", "--company", "Fronteira", "--title", "Pleno", "--match", "80",
             "--seniority", "pleno", "--hours", "100", "--referral", "--ts-seed", "123", "--slug", "Sim_Fronteira"])
    meta = zb.parse_frontmatter((vault / "10_Simulacoes" / "Sim_Fronteira.md").read_text(encoding="utf-8"))
    assert meta["propensity"] == pytest.approx(r1["propensity"])
    assert [float(v) for v in meta["feature_vector"]] == r1["feature_vector"]
    assert meta["feature_schema"] == "v2"
    assert meta["engine"] == "heuristic_ts"


def test_vetoed_simulation_logs_propensity_one(vault: Path):
    res = zb.evaluate_job(_job(aggregator=True), zb.load_graph(vault))
    assert res["propensity"] == 1.0


def test_log_feedback_with_simulation_creates_labeled_ipw_example(vault: Path):
    zb.main(["--vault", str(vault), "evaluate-job", "--company", "Acme", "--title", "Dev Jr", "--match", "90",
             "--seniority", "junior", "--hours", "10", "--slug", "Sim_Origem"])
    zb.main(["--vault", str(vault), "log-feedback", "--company", "Acme", "--title", "Dev Jr", "--outcome", "recusa",
             "--reason", "Reprovado", "--simulation", "Sim_Origem", "--slug", "FB_Origem"])
    sim = zb.parse_frontmatter((vault / "10_Simulacoes" / "Sim_Origem.md").read_text(encoding="utf-8"))
    fb = zb.parse_frontmatter((vault / "08_Feedback" / "FB_Origem.md").read_text(encoding="utf-8"))
    assert fb["label"] == 0
    assert fb["propensity"] == pytest.approx(sim["propensity"])
    assert fb["feature_vector"] == sim["feature_vector"]
    X, y, w = zb.collect_labeled_feedback(zb.load_graph(vault))
    assert len(X) == 1 and y == [0] and w[0] == pytest.approx(1.0 / max(sim["propensity"], zb.PROPENSITY_FLOOR))


# ============================== L2 + Platt em dataset sintético (~100 amostras) ==============================

@pytest.mark.parametrize("backend", ["sklearn", "fallback"])
def test_l2_platt_brier_and_log_loss_on_synthetic_dataset(backend, monkeypatch):
    if backend == "sklearn":
        pytest.importorskip("sklearn")
    else:
        monkeypatch.setattr(zb, "ML_BACKEND", "fallback")
    X, y = synthetic_dataset(100, seed=7)
    zb._MODEL_CACHE.clear()
    rep = zb.train_calibrated_model(X, y, backend=backend)
    zb._MODEL_CACHE.clear()
    rep2 = zb.train_calibrated_model(X, y, backend=backend)

    assert rep["backend"] == backend
    assert rep["calibration"] == "sigmoid"
    assert rep["n_samples"] == 100
    for k in ("brier_score_loss", "log_loss"):
        assert math.isfinite(rep[k])
        assert rep[k] == rep2[k], f"{k} não reprodutível"
    # Fora da amostra, o modelo calibrado bate o preditor constante (prevalência)
    assert 0.0 < rep["brier_score_loss"] < rep["baseline_brier"]
    assert 0.0 < rep["log_loss"] < rep["baseline_log_loss"]
    p = rep["predict"]([0.95, 1, 0, 0, 1, 1, 0, 1, 0.9])
    q = rep["predict"]([0.05, 0, 0, 1, 0, 0, 1, 0, 0.0])
    assert 0.0 < q < p < 1.0


def test_metric_functions_match_definitions(monkeypatch):
    y = [1, 0, 1, 1, 0]
    p = [0.9, 0.2, 0.6, 0.7, 0.4]
    exp_brier = sum((pi - yi) ** 2 for yi, pi in zip(y, p)) / 5
    exp_ll = -sum(yi * math.log(pi) + (1 - yi) * math.log(1 - pi) for yi, pi in zip(y, p)) / 5
    assert zb.brier(y, p) == pytest.approx(exp_brier)
    assert zb.logloss(y, p) == pytest.approx(exp_ll)
    monkeypatch.setattr(zb, "ML_BACKEND", "fallback")
    assert zb.brier(y, p) == pytest.approx(exp_brier)
    assert zb.logloss(y, p) == pytest.approx(exp_ll)


def test_fallback_used_cleanly_when_sklearn_unavailable(monkeypatch):
    monkeypatch.setattr(zb, "_sklearn_available", lambda: False)
    X, y = synthetic_dataset(100, seed=11)
    zb._MODEL_CACHE.clear()
    rep = zb.train_calibrated_model(X, y, backend="auto")
    assert rep["backend"] == "fallback"
    assert rep["brier_score_loss"] < rep["baseline_brier"]


def test_too_few_minority_examples_falls_back_to_heuristic():
    with pytest.raises(ValueError):
        zb.train_calibrated_model([[0.5] * 9] * 40, [1] * 37 + [0] * 3)


def test_forbidden_models_are_not_used():
    src = (HERE / "zaedro_brain.py").read_text(encoding="utf-8")
    assert zb.CALIBRATION_METHOD == "sigmoid"
    assert not re.search(r"IsotonicRegression\s*\(|method\s*=\s*[\"']isotonic|from sklearn\.isotonic", src)
    assert not re.search(r"MLPClassifier|sklearn\.neural_network|torch|tensorflow|keras", src)


def test_dashboard_reports_brier_and_log_loss_with_30_plus_labels(vault: Path):
    write_labeled_feedbacks(vault, n=100)
    zb.sync_dashboard(zb.load_graph(vault), vault=vault)
    dash = (vault / zb.DASHBOARD_NAME).read_text(encoding="utf-8")
    assert re.search(r"\| `brier_score_loss` \| `0\.\d{4}`", dash)
    assert re.search(r"\| `log_loss` \| `0\.\d{4}`", dash)
    assert "l2_platt" in dash and 'method="sigmoid"' in dash


def test_dashboard_shows_waiting_state_below_30_labels(vault: Path):
    zb.sync_dashboard(zb.load_graph(vault), vault=vault)
    dash = (vault / zb.DASHBOARD_NAME).read_text(encoding="utf-8")
    assert "heuristic_ts" in dash and "aguardando ≥ 30" in dash
    assert "[[Prompt_Injection_CV]]" in dash


# ============================== --explain-graph (Canvas focal) ==============================

def test_explain_graph_writes_valid_focal_canvas(vault: Path):
    zb.main(["--vault", str(vault), "evaluate-job", "--company", "LEVTY", "--title", "Trainee", "--match", "92",
             "--seniority", "trainee", "--hours", "12", "--local-uberlandia", "--projects", "Projeto_AgroTracer",
             "--slug", "Sim_LEVTY_Teste", "--explain-graph"])
    out = vault / "10_Simulacoes" / "Sim_Explicada_LEVTY_Teste.canvas"
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    bc.validate_json_canvas(data, vault)

    files = {n["file"] for n in data["nodes"] if n["type"] == "file"}
    fired = {"Stack_Nitida_E_Deploy", "Timing_Primeiras_24h", "Regra_80_20_Senioridade",
             "Vaga_Excepcional_LEVTY", "Projeto_AgroTracer"}
    assert {Path(f).stem for f in files} == fired | {"Sim_LEVTY_Teste"}  # somente neurônios que dispararam
    labels = [e["label"] for e in data["edges"]]
    assert all(re.match(r"^(VETO )?[+-]\d+\.\d{3}", lb) or lb.startswith("registrada") for lb in labels)
    assert all(e["toNode"] in {"explain_decision", "explain_simulation"} for e in data["edges"])


def test_explain_graph_shows_vetos_on_the_right_without_saving(vault: Path):
    zb.main(["--vault", str(vault), "evaluate-job", "--company", "Agg", "--title", "Senior", "--match", "60",
             "--seniority", "senior", "--hours", "5", "--aggregator", "--no-save", "--explain-graph", "--slug", "Sim_Veto"])
    assert not list((vault / "10_Simulacoes").glob("*.md"))
    data = json.loads((vault / "10_Simulacoes" / "Sim_Explicada_Veto.canvas").read_text(encoding="utf-8"))
    bc.validate_json_canvas(data, vault)
    veto_nodes = [n for n in data["nodes"] if n["id"].startswith("veto_")]
    assert len(veto_nodes) >= 3
    assert {n["x"] for n in veto_nodes} == {1340}
    assert all(e["label"].startswith("VETO -") for e in data["edges"] if e["fromNode"].startswith("veto_"))


def test_json_canvas_validator_rejects_bad_payloads():
    good = {"nodes": [{"id": "a", "type": "text", "text": "x", "x": 0, "y": 0, "width": 10, "height": 10}], "edges": []}
    bc.validate_json_canvas(good)
    for bad in (
        {"nodes": [{"id": "a", "type": "card", "x": 0, "y": 0, "width": 1, "height": 1}], "edges": []},
        {"nodes": good["nodes"], "edges": [{"id": "e", "fromNode": "a", "toNode": "zz"}]},
        {"nodes": good["nodes"] + good["nodes"], "edges": []},
        {"nodes": [{**good["nodes"][0], "color": "red"}], "edges": []},
    ):
        with pytest.raises(AssertionError):
            bc.validate_json_canvas(bad)


# ============================== Auto-sync do Canvas ==============================

def _canvas_text(vault: Path) -> str:
    return (vault / bc.CANVAS_FILENAME).read_text(encoding="utf-8")


def test_sync_dashboard_regenerates_canvas(vault: Path):
    assert not (vault / bc.CANVAS_FILENAME).exists()
    zb.main(["--vault", str(vault), "sync-dashboard"])
    assert "Comunidade_Funil_Vagas" in _canvas_text(vault)


def test_evaluate_job_save_regenerates_canvas_and_no_save_does_not(vault: Path):
    zb.main(["--vault", str(vault), "evaluate-job", "--company", "X", "--title", "Y", "--match", "90",
             "--seniority", "junior", "--no-save"])
    assert not (vault / bc.CANVAS_FILENAME).exists()
    zb.main(["--vault", str(vault), "evaluate-job", "--company", "X", "--title", "Y", "--match", "90",
             "--seniority", "junior", "--slug", "Sim_Auto_Canvas"])
    assert "Sim_Auto_Canvas" in _canvas_text(vault)


def test_log_feedback_regenerates_canvas_with_new_weights(vault: Path):
    zb.main(["--vault", str(vault), "sync-dashboard"])
    before = _canvas_text(vault)
    assert "FB_Auto_Canvas" not in before
    zb.main(["--vault", str(vault), "log-feedback", "--company", "Z", "--title", "W", "--outcome", "oferta",
             "--reason", "Oferta", "--neurons", "Formula_XYZ_30_Segundos", "--learning-rate", "0.1", "--slug", "FB_Auto_Canvas"])
    after = _canvas_text(vault)
    assert "FB_Auto_Canvas" in after
    row = next(l for l in json.loads(after)["nodes"] if l["id"] == "card_aprendizados")["text"]
    assert re.search(r"\[\[Formula_XYZ_30_Segundos\\\|[^\]]+\]\] \| `\+1\.00`", row)


def test_canvas_regeneration_failure_is_a_warning_not_a_crash(vault: Path, capsys):
    (vault / "Nota_Solta_Raiz.md").write_text("---\ntype: nota\nlayer: x\nstatus: x\nupdated: 2026-12-18\n---\n# Solta\n", encoding="utf-8")
    zb.main(["--vault", str(vault), "log-feedback", "--company", "A", "--title", "B", "--outcome", "avanco",
             "--reason", "r", "--slug", "FB_Aviso"])
    assert (vault / "08_Feedback" / "FB_Aviso.md").exists()
    assert "AVISO: Canvas" in capsys.readouterr().err


# ============================== Comunidades (GraphRAG leve) & Kaedro ==============================

def test_community_summaries_are_generated_and_stable(vault: Path):
    nodes = zb.load_graph(vault)
    changed = zb.build_community_summaries(nodes, vault=vault)
    assert {p.stem for p in changed} == {"Comunidade_Funil_Vagas", "Comunidade_Entrevistas_STARR",
                                         "Comunidade_Engenharia_Qualidade", "Comunidade_Game_Dev_Kaedro"}
    assert zb.build_community_summaries(zb.load_graph(vault), vault=vault) == []  # sem mudança, sem reescrita

    funil = (vault / zb.COMMUNITY_DIR / "Comunidade_Funil_Vagas.md").read_text(encoding="utf-8")
    assert "—`evidence_for`→" in funil and "```dataview" in funil
    kaedro = (vault / zb.COMMUNITY_DIR / "Comunidade_Game_Dev_Kaedro.md").read_text(encoding="utf-8")
    assert "[[Game_Dev_Godot]]" in kaedro and "[[Projeto_Atakan]]" in kaedro
    stems = {p.stem for p in vault.rglob("*.md")}
    for md in (vault / zb.COMMUNITY_DIR).glob("*.md"):
        for t in re.findall(r"\[\[([^\]|#]+)", md.read_text(encoding="utf-8")):
            assert t in stems


def test_kaedro_domain_stays_out_of_job_evaluation(vault: Path):
    res = zb.evaluate_job(_job(projects="Projeto_Atakan"), zb.load_graph(vault))
    assert "Game_Dev_Godot" not in res["fired_neurons"]


def test_real_vault_has_communities_kaedro_plan_and_graph_color():
    for stem in ("Comunidade_Funil_Vagas", "Comunidade_Entrevistas_STARR", "Comunidade_Engenharia_Qualidade",
                 "Comunidade_Game_Dev_Kaedro"):
        assert (zb.VAULT / zb.COMMUNITY_DIR / f"{stem}.md").exists()
    assert (zb.VAULT / "01_Dominios" / "Game_Dev_Godot.md").exists()
    assert (zb.VAULT / "09_Projetos" / "Projeto_Atakan.md").exists()
    graph = json.loads((zb.VAULT / ".obsidian" / "graph.json").read_text(encoding="utf-8"))
    assert any(g["query"] == "tag:#comunidade" for g in graph["colorGroups"])
    canvas = (zb.VAULT / bc.CANVAS_FILENAME).read_text(encoding="utf-8")
    assert "[[00_Plano_Evolucao_Zaedro_Brain|" in canvas
    assert "card_comunidades" in canvas
