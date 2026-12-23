"""Testes automatizados para o motor decisório Zaedro Brain e integridade do cofre Obsidian."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import seed_vault as sv
import zaedro_brain as zb


def _write_node(vault: Path, rel: str, content: str) -> Path:
    p = vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content.strip() + "\n", encoding="utf-8")
    return p


@pytest.fixture
def sample_vault(tmp_path: Path) -> Path:
    _write_node(
        tmp_path,
        "01_Dominios/Campanha_Emprego.md",
        """---
type: dominio
layer: input
status: ativo
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - dominio
---
# Domínio — Campanha
""",
    )
    _write_node(
        tmp_path,
        "03_Aprendizados/Timing_Primeiras_24h.md",
        """---
type: aprendizado
layer: hidden
status: validado
weight: 0.80
confidence: 0.85
updated: 2026-12-18
tags:
  - aprendizado
  - timing
---
# Timing
Corpo original preservado.
""",
    )
    _write_node(
        tmp_path,
        "03_Aprendizados/Stack_Nitida_E_Deploy.md",
        """---
type: aprendizado
layer: hidden
status: validado
weight: 0.85
confidence: 0.90
updated: 2026-12-18
tags:
  - aprendizado
---
# Stack
""",
    )
    _write_node(
        tmp_path,
        "04_Decisoes/Regra_80_20_Senioridade.md",
        """---
type: decisao
layer: output
status: aceita
weight: 0.90
confidence: 0.95
updated: 2026-12-18
tags:
  - decisao
---
# Regra 80/20
""",
    )
    _write_node(
        tmp_path,
        "04_Decisoes/Proibir_Agregadores_Jobgether.md",
        """---
type: decisao
layer: output
status: aceita
weight: 1.0
confidence: 0.98
updated: 2026-12-18
tags:
  - decisao
---
# Proibir Agregadores
""",
    )
    _write_node(
        tmp_path,
        "04_Decisoes/Vaga_Excepcional_LEVTY.md",
        """---
type: decisao
layer: output
status: ativa
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - decisao
---
# LEVTY
""",
    )
    _write_node(
        tmp_path,
        "05_Restricoes/Disparo_Massa_Cego.md",
        """---
type: restricao
layer: inhibitory
status: ativa
weight: -0.80
confidence: 0.85
updated: 2026-12-18
tags:
  - restricao
  - veto
---
# Disparo em Massa
""",
    )
    _write_node(
        tmp_path,
        "05_Restricoes/Zero_Match_Stack.md",
        """---
type: restricao
layer: inhibitory
status: ativa
weight: -1.0
confidence: 0.99
updated: 2026-12-18
tags:
  - restricao
---
# Zero Match
""",
    )
    _write_node(
        tmp_path,
        "05_Restricoes/Inflacao_Titulos_Escopo.md",
        """---
type: restricao
layer: inhibitory
status: ativa
weight: -0.90
confidence: 0.95
updated: 2026-12-18
tags:
  - restricao
---
# Inflacao
""",
    )
    _write_node(
        tmp_path,
        "09_Projetos/Projeto_AgroTracer.md",
        """---
type: projeto
layer: portfolio
status: ativo
weight: 1.0
confidence: 1.0
updated: 2026-12-18
tags:
  - projeto
---
# AgroTracer
""",
    )
    return tmp_path


def _job_args(**overrides):
    base = dict(
        company="EmpresaX",
        title="Dev Backend Jr",
        match=88.0,
        seniority="junior",
        hours=12.0,
        referral=False,
        aggregator=False,
        local_uberlandia=False,
        english_fluent_required=False,
        projects="",
        slug=None,
        no_save=False,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


# ==================== Frontmatter Tests ====================

def test_parse_frontmatter_handles_crlf_and_negative_floats():
    text = "---\r\ntype: restricao\r\nweight: -0.95\r\ntags:\r\n  - restricao\r\n  - veto\r\n---\r\n# Corpo\r\n"
    meta = zb.parse_frontmatter(text)
    assert meta["type"] == "restricao"
    assert meta["weight"] == pytest.approx(-0.95)
    assert meta["tags"] == ["restricao", "veto"]


def test_parse_frontmatter_empty_when_missing():
    assert zb.parse_frontmatter("# Nota sem frontmatter\nTexto") == {}


def test_update_frontmatter_preserves_tags_and_body():
    original = (
        "---\n"
        "type: aprendizado\n"
        "weight: 0.80\n"
        "confidence: 0.85\n"
        "tags:\n"
        "  - aprendizado\n"
        "  - timing\n"
        "---\n"
        "# Titulo\n\nTexto com [[Campanha_Emprego]].\n"
    )
    updated = zb.update_frontmatter_fields(original, {"weight": 0.9, "updated": "2026-12-18"})
    meta = zb.parse_frontmatter(updated)
    assert meta["weight"] == pytest.approx(0.9)
    assert meta["confidence"] == pytest.approx(0.85)
    assert meta["updated"] == "2026-12-18"
    assert meta["tags"] == ["aprendizado", "timing"]
    assert "# Titulo\n\nTexto com [[Campanha_Emprego]].\n" in updated


def test_update_frontmatter_prepends_when_missing():
    updated = zb.update_frontmatter_fields("# Sem FM\n", {"weight": 0.5})
    assert updated.startswith("---\nweight: 0.5\n---\n# Sem FM")


# ==================== Evaluate Job & Simulations Tests ====================

def test_evaluate_job_approve_and_portfolio_boost(sample_vault: Path):
    nodes = zb.load_graph(sample_vault)
    res_plain = zb.evaluate_job(_job_args(match=88, seniority="junior", hours=12), nodes)
    res_proj = zb.evaluate_job(
        _job_args(match=88, seniority="junior", hours=12, projects="Projeto_AgroTracer,Inexistente"),
        nodes,
    )
    assert res_plain["verdict"] == "APROVAR"
    assert res_proj["verdict"] == "APROVAR"
    assert res_proj["score"] >= res_plain["score"]
    assert "Projeto_AgroTracer" in res_proj["fired_neurons"]
    assert "Inexistente" not in res_proj["fired_neurons"]


def test_evaluate_job_vetoes_all_hard_rules(sample_vault: Path):
    nodes = zb.load_graph(sample_vault)

    # Aggregator veto
    r_agg = zb.evaluate_job(_job_args(aggregator=True), nodes)
    assert r_agg["verdict"] == "VETAR"
    assert r_agg["score"] <= 15.0

    # Match < 75 veto
    r_match = zb.evaluate_job(_job_args(match=74.9), nodes)
    assert r_match["verdict"] == "VETAR"

    # Seniority veto
    r_sen = zb.evaluate_job(_job_args(seniority="senior"), nodes)
    assert r_sen["verdict"] == "VETAR"

    # Fluent English veto
    r_eng = zb.evaluate_job(_job_args(english_fluent_required=True), nodes)
    assert r_eng["verdict"] == "VETAR"


def test_evaluate_job_boundary_revisar_and_old_job(sample_vault: Path):
    nodes = zb.load_graph(sample_vault)
    # Match exatamente 75 (não veta), vaga antiga (>168h), pleno com match < 85 -> REVISAR
    res = zb.evaluate_job(_job_args(match=75.0, seniority="pleno", hours=200.0), nodes)
    assert res["verdict"] == "REVISAR"
    assert res["veto_reasons"] == []


def test_evaluate_job_cli_saves_simulation_and_respects_no_save(sample_vault: Path):
    zb.main([
        "--vault", str(sample_vault),
        "evaluate-job",
        "--company", "Acme",
        "--title", "Dev Java Jr",
        "--match", "90",
        "--seniority", "junior",
        "--hours", "10",
        "--no-save",
    ])
    assert not (sample_vault / "10_Simulacoes").exists()

    zb.main([
        "--vault", str(sample_vault),
        "evaluate-job",
        "--company", "Acme",
        "--title", "Dev Java Jr",
        "--match", "90",
        "--seniority", "junior",
        "--hours", "10",
        "--projects", "Projeto_AgroTracer",
        "--slug", "Sim_Teste_Acme",
    ])
    sim_file = sample_vault / "10_Simulacoes" / "Sim_Teste_Acme.md"
    assert sim_file.exists()
    text = sim_file.read_text(encoding="utf-8")
    meta = zb.parse_frontmatter(text)
    assert meta["type"] == "simulacao"
    assert meta["verdict"] == "APROVAR"
    assert meta["weight"] > 0
    assert "[[Projeto_AgroTracer]]" in text
    assert "[[Stack_Nitida_E_Deploy]]" in text
    assert (sample_vault / "00_Dashboard_Zaedro.md").exists()


# ==================== Feedback & Recalibration Tests ====================

def test_recalibrate_excitatory_positive_and_clamping(sample_vault: Path):
    node_path = sample_vault / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    res = zb.recalibrate_node(node_path, "entrevista", learning_rate=0.10)
    assert res["old_weight"] == pytest.approx(0.80)
    assert res["new_weight"] == pytest.approx(0.90)
    assert res["new_confidence"] > res["old_confidence"]

    # Clamping no teto 1.0
    res2 = zb.recalibrate_node(node_path, "oferta", learning_rate=0.50)
    assert res2["new_weight"] == pytest.approx(1.0)
    assert res2["new_confidence"] == pytest.approx(1.0)

    # Corpo original preservado
    assert "Corpo original preservado." in node_path.read_text(encoding="utf-8")


def test_recalibrate_excitatory_negative_and_floor(sample_vault: Path):
    node_path = sample_vault / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    res = zb.recalibrate_node(node_path, "recusa", learning_rate=0.10)
    assert res["new_weight"] < res["old_weight"]
    assert res["new_confidence"] < res["old_confidence"]

    res_floor = zb.recalibrate_node(node_path, "recusa", learning_rate=2.0)
    assert res_floor["new_weight"] == pytest.approx(0.05)
    assert res_floor["new_confidence"] >= 0.10


def test_recalibrate_inhibitory_neuron_direction(sample_vault: Path):
    node_path = sample_vault / "05_Restricoes" / "Disparo_Massa_Cego.md"
    # Recusa confirma inibição -> peso fica MAIS negativo e confiança sobe
    r_neg = zb.recalibrate_node(node_path, "recusa", learning_rate=0.10)
    assert r_neg["new_weight"] < r_neg["old_weight"]  # -0.88 < -0.80
    assert r_neg["new_confidence"] > r_neg["old_confidence"]

    # Entrevista suaviza inibição -> peso fica menos negativo (mais próximo de -0.05)
    r_pos = zb.recalibrate_node(node_path, "entrevista", learning_rate=0.10)
    assert r_pos["new_weight"] > r_neg["new_weight"]


def test_recalibrate_invalid_outcome_raises(sample_vault: Path):
    node_path = sample_vault / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    with pytest.raises(ValueError):
        zb.recalibrate_node(node_path, "invalido")


def test_log_feedback_cli_handles_missing_neurons_and_no_recalibrate(sample_vault: Path):
    timing_path = sample_vault / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    before = zb.parse_frontmatter(timing_path.read_text(encoding="utf-8"))["weight"]

    # --no-recalibrate não altera peso
    zb.main([
        "--vault", str(sample_vault),
        "log-feedback",
        "--company", "BetaCorp",
        "--title", "Dev Jr",
        "--outcome", "sem_resposta",
        "--reason", "Sem retorno apos 14 dias",
        "--neurons", "Timing_Primeiras_24h,Neuronio_Fantasma",
        "--slug", "FB_NoRecal",
        "--no-recalibrate",
    ])
    after_no_recal = zb.parse_frontmatter(timing_path.read_text(encoding="utf-8"))["weight"]
    assert after_no_recal == pytest.approx(before)

    # Sem --no-recalibrate recalibra e não gera wikilink quebrado para Neuronio_Fantasma
    zb.main([
        "--vault", str(sample_vault),
        "log-feedback",
        "--company", "BetaCorp",
        "--title", "Dev Jr",
        "--outcome", "entrevista",
        "--reason", "Convite para entrevista tecnica",
        "--neurons", "Timing_Primeiras_24h,Neuronio_Fantasma",
        "--slug", "FB_Recal",
    ])
    after_recal = zb.parse_frontmatter(timing_path.read_text(encoding="utf-8"))["weight"]
    assert after_recal > before

    fb_text = (sample_vault / "08_Feedback" / "FB_Recal.md").read_text(encoding="utf-8")
    assert "[[Timing_Primeiras_24h]]" in fb_text
    assert "[[Neuronio_Fantasma]]" not in fb_text
    assert "`Neuronio_Fantasma`" in fb_text


def test_log_feedback_empty_neurons(sample_vault: Path):
    zb.main([
        "--vault", str(sample_vault),
        "log-feedback",
        "--company", "Gamma",
        "--title", "Estagio",
        "--outcome", "avanco",
        "--reason", "Teste tecnico liberado",
        "--slug", "FB_Empty",
    ])
    assert (sample_vault / "08_Feedback" / "FB_Empty.md").exists()


# ==================== Real Vault Integrity Tests ====================

def test_real_vault_has_all_9_layers_and_portfolio_projects():
    expected_dirs = [
        "01_Dominios",
        "02_Skills",
        "03_Aprendizados",
        "04_Decisoes",
        "05_Restricoes",
        "07_Evidencias",
        "08_Feedback",
        "09_Projetos",
        "10_Simulacoes",
    ]
    for d in expected_dirs:
        folder = zb.VAULT / d
        assert folder.is_dir(), f"Pasta ausente: {folder}"
        mds = list(folder.glob("*.md"))
        assert len(mds) >= 1, f"Pasta vazia (sem .md): {folder}"

    # Verifica nós reais de portfólio
    aura = (zb.VAULT / "09_Projetos" / "Projeto_Aura_Clinic.md").read_text(encoding="utf-8")
    agro = (zb.VAULT / "09_Projetos" / "Projeto_AgroTracer.md").read_text(encoding="utf-8")
    health = (zb.VAULT / "09_Projetos" / "Projeto_HealthWay.md").read_text(encoding="utf-8")
    assert "Java 17" in aura and "Spring Boot 3" in aura and "Docker" in aura
    assert "FastAPI" in agro and "384" in agro and "HMAC" in agro and "Redis" in agro
    assert "Java" in health and "MySQL" in health


def test_real_vault_graph_json_has_all_10_color_groups():
    graph_path = zb.VAULT / ".obsidian" / "graph.json"
    data = json.loads(graph_path.read_text(encoding="utf-8"))
    queries = {g["query"]: g["color"]["rgb"] for g in data["colorGroups"]}
    expected_tags = [
        "tag:#hub",
        "tag:#dominio",
        "tag:#skill",
        "tag:#aprendizado",
        "tag:#decisao",
        "tag:#restricao",
        "tag:#evidencia",
        "tag:#feedback",
        "tag:#projeto",
        "tag:#simulacao",
    ]
    for tag in expected_tags:
        assert tag in queries, f"Grupo de cor ausente em graph.json: {tag}"
    assert len(set(queries.values())) == len(queries), "Cores duplicadas em graph.json"


def test_real_vault_zero_broken_wikilinks_and_valid_frontmatter():
    all_mds = zb.iter_markdown(zb.VAULT)
    stems = {p.stem for p in all_mds}
    broken = []

    for md in all_mds:
        text = md.read_text(encoding="utf-8")
        meta = zb.parse_frontmatter(text)
        for req_key in ("type", "layer", "status", "updated"):
            assert req_key in meta, f"Frontmatter incompleto ({req_key}) em {md}"

        for target in re.findall(r"\[\[([^\]|#]+)", text):
            # Ignora literais de documentação como [[links]]
            if target == "links":
                continue
            if target not in stems:
                broken.append((md.name, target))

    assert broken == [], f"Wikilinks quebrados encontrados: {broken}"


def test_real_dashboard_lists_new_layers():
    dash = (zb.VAULT / "00_Dashboard_Zaedro.md").read_text(encoding="utf-8")
    for section in (
        "Portfólio & Projetos Reais",
        "Evidências & Fontes Primárias",
        "Feedbacks & Retroalimentação",
        "Simulações de Vagas Avaliadas",
        "log-feedback",
    ):
        assert section in dash


# ==================== Regression Tests (Review Fixes) ====================

def test_sanitize_slug_folds_portuguese_diacritics():
    assert zb.sanitize_slug("São Paulo Júnior — Ação") == "Sao_Paulo_Junior_Acao"


def test_parse_frontmatter_ignores_comments_and_non_finite_floats():
    text = "---\n# comentario: ignorado\nweight: nan\nconfidence: inf\nstatus: ativo\n---\n# Body\n"
    meta = zb.parse_frontmatter(text)
    assert meta["status"] == "ativo"
    assert not isinstance(meta["weight"], float)
    assert not isinstance(meta["confidence"], float)
    assert "# comentario" not in meta


def test_update_frontmatter_preserves_crlf_line_endings():
    original = "---\r\ntype: aprendizado\r\nweight: 0.80\r\n---\r\n# Corpo\r\nLinha 2\r\n"
    updated = zb.update_frontmatter_fields(original, {"weight": 0.90})
    assert "\r\n" in updated
    # Nenhuma quebra LF isolada
    assert updated.replace("\r\n", "") == updated.replace("\r\n", "").replace("\n", "")
    assert zb.parse_frontmatter(updated)["weight"] == pytest.approx(0.90)


def test_evaluate_job_rejects_invalid_match_and_hours(sample_vault: Path):
    nodes = zb.load_graph(sample_vault)
    for bad_match in (-0.1, 100.1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            zb.evaluate_job(_job_args(match=bad_match), nodes)
    for bad_hours in (-1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            zb.evaluate_job(_job_args(hours=bad_hours), nodes)


def test_evaluate_job_deduplicates_projects_and_rejects_non_project_nodes(sample_vault: Path):
    nodes = zb.load_graph(sample_vault)
    res = zb.evaluate_job(
        _job_args(projects="Projeto_AgroTracer,Projeto_AgroTracer,Disparo_Massa_Cego,Campanha_Emprego"),
        nodes,
    )
    proj_signals = [s for s in res["signals"] if s[0] == "Projeto_AgroTracer"]
    assert len(proj_signals) == 1
    assert "Disparo_Massa_Cego" not in res["fired_neurons"]
    assert "Campanha_Emprego" not in res["fired_neurons"]
    assert res["ignored_projects"] == ["Disparo_Massa_Cego", "Campanha_Emprego"]


def test_evaluate_job_uses_recalibrated_weights_on_all_branches(sample_vault: Path):
    levty_path = sample_vault / "04_Decisoes" / "Vaga_Excepcional_LEVTY.md"
    before_nodes = zb.load_graph(sample_vault)
    before = zb.evaluate_job(_job_args(local_uberlandia=True), before_nodes)
    sig_before = dict((s[0], s[1]) for s in before["signals"])["Vaga_Excepcional_LEVTY"]

    # Recalibra peso de Vaga_Excepcional_LEVTY para baixo
    zb.recalibrate_node(levty_path, "recusa", learning_rate=0.50)
    after_nodes = zb.load_graph(sample_vault)
    after = zb.evaluate_job(_job_args(local_uberlandia=True), after_nodes)
    sig_after = dict((s[0], s[1]) for s in after["signals"])["Vaga_Excepcional_LEVTY"]
    assert sig_after < sig_before


def test_save_simulation_avoids_broken_wikilinks_in_partial_vault(sample_vault: Path):
    # sample_vault propositalmente não possui Referrals_Multiplicador_10x
    zb.main([
        "--vault", str(sample_vault),
        "evaluate-job",
        "--company", "ParcialCorp",
        "--title", "Dev Jr",
        "--match", "88",
        "--seniority", "junior",
        "--hours", "10",
        "--referral",
        "--slug", "Sim_Parcial",
    ])
    sim_text = (sample_vault / "10_Simulacoes" / "Sim_Parcial.md").read_text(encoding="utf-8")
    assert "[[Referrals_Multiplicador_10x]]" not in sim_text
    assert "`Referrals_Multiplicador_10x`" in sim_text
    assert "[[Campanha_Emprego]]" in sim_text


def test_recalibrate_rejects_invalid_learning_rate(sample_vault: Path):
    node_path = sample_vault / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    for bad_lr in (0.0, -0.1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            zb.recalibrate_node(node_path, "entrevista", learning_rate=bad_lr)


def test_seed_vault_no_overwrite_preserves_recalibrated_weights(sample_vault: Path):
    sv.main(["--vault", str(sample_vault)])
    timing_path = sample_vault / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    zb.recalibrate_node(timing_path, "recusa", learning_rate=0.25)
    recalibrated_weight = zb.parse_frontmatter(timing_path.read_text(encoding="utf-8"))["weight"]

    # Com --no-overwrite, peso recalibrado é preservado
    sv.main(["--vault", str(sample_vault), "--no-overwrite"])
    after_weight = zb.parse_frontmatter(timing_path.read_text(encoding="utf-8"))["weight"]
    assert after_weight == pytest.approx(recalibrated_weight)
