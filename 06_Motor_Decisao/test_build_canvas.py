"""Testes automatizados para build_canvas.py e integridade visual/estrutural do Obsidian Canvas."""
import json
import re
import shutil
from pathlib import Path

import pytest

import build_canvas as bc


def _write_md(vault: Path, rel: str, content: str) -> Path:
    p = vault / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content.strip() + "\n", encoding="utf-8")
    return p


@pytest.fixture
def tmp_vault(tmp_path: Path) -> Path:
    d = tmp_path / "vault"
    d.mkdir()
    return d


@pytest.fixture
def real_vault_copy(tmp_path: Path) -> Path:
    dst = tmp_path / "real_vault_copy"
    shutil.copytree(
        bc.DEFAULT_VAULT,
        dst,
        ignore=shutil.ignore_patterns(".git", ".obsidian", ".venv", "__pycache__", ".pytest_cache", ".tmp_*"),
    )
    (dst / bc.CANVAS_FILENAME).unlink(missing_ok=True)
    return dst


def test_real_vault_canvas_is_valid_complete_and_readable(real_vault_copy: Path):
    stats = bc.build_canvas(real_vault_copy)
    canvas_path = real_vault_copy / bc.CANVAS_FILENAME
    assert canvas_path.exists()

    data = json.loads(canvas_path.read_text(encoding="utf-8"))
    nodes = data["nodes"]
    edges = data["edges"]

    assert stats["groups"] == 8
    assert stats["edges"] == len(edges) == 8
    # Todos os arquivos reais do cofre (nós + 00_Dashboard_Zaedro.md) estão espelhados; Runs/ e Inbox/ ficam de fora (Fase 8)
    real_mds = bc.iter_markdown(real_vault_copy)
    assert stats["linked_files"] == len(real_mds)

    # Nenhum card minúsculo tipo file espremido
    assert all(n["type"] in ("group", "text") for n in nodes)

    # Proporção widescreen legível (evita torres finas ilegíveis)
    max_x = max(n["x"] + n["width"] for n in nodes)
    max_y = max(n["y"] + n["height"] for n in nodes)
    aspect = max_x / max_y
    assert 1.3 <= aspect <= 2.2, f"Proporção fora do ideal widescreen: {aspect:.2f}"

    # Cores hex válidas no padrão JSON Canvas 1.0
    hex_re = re.compile(r"^#[0-9a-fA-F]{6}$")
    for n in nodes:
        assert hex_re.match(n["color"]), f"Cor inválida em {n['id']}: {n['color']}"


def test_empty_vault_builds_clean_canvas(tmp_vault: Path):
    stats = bc.build_canvas(tmp_vault)
    out = tmp_vault / bc.CANVAS_FILENAME
    assert out.exists()
    assert stats["linked_files"] == 0
    assert stats["groups"] == 8


def test_simulations_layout_handles_1_2_and_3_plus_entries(tmp_vault: Path):
    for count in (1, 2, 3):
        sim_dir = tmp_vault / "10_Simulacoes"
        if sim_dir.exists():
            shutil.rmtree(sim_dir)
        for i in range(1, count + 1):
            _write_md(
                tmp_vault,
                f"10_Simulacoes/Sim_{i}.md",
                f"""---
type: simulacao
status: aprovada
verdict: APROVAR
score: {80 + i}.0
weight: 0.8{i}
confidence: 0.9
---
# Simulação — Empresa {i} | Vaga Backend
""",
            )
        stats = bc.build_canvas(tmp_vault)
        assert stats["linked_files"] == count
        data = json.loads((tmp_vault / bc.CANVAS_FILENAME).read_text(encoding="utf-8"))
        sim_cards = [n for n in data["nodes"] if n["id"].startswith("card_sim")]
        if count <= 2:
            assert len(sim_cards) == count
        else:
            assert len(sim_cards) == 1
            assert sim_cards[0]["id"] == "card_sims_table"


def test_pipe_characters_and_missing_frontmatter_are_sanitized(tmp_vault: Path):
    _write_md(
        tmp_vault,
        "03_Aprendizados/Nota_Com_Pipe.md",
        "# Aprendizado — Regra A | Regra B [v2] \\ Título Extremamente Longo (Com Parêntese Incompleto\n\nSem frontmatter.\n",
    )
    stats = bc.build_canvas(tmp_vault)
    assert stats["linked_files"] == 1
    data = json.loads((tmp_vault / bc.CANVAS_FILENAME).read_text(encoding="utf-8"))
    card = next(n for n in data["nodes"] if n["id"] == "card_aprendizados")
    # Em tabelas Markdown do Obsidian, o pipe de alias deve ser escapado como \|
    assert "[[Nota_Com_Pipe\\|" in card["text"]
    assert "Regra A · Regra B (v2) /" in card["text"]
    assert "—" in card["text"]


def test_real_vault_tables_escape_wikilink_pipes_and_labels_are_clean(real_vault_copy: Path):
    bc.build_canvas(real_vault_copy)
    data = json.loads((real_vault_copy / bc.CANVAS_FILENAME).read_text(encoding="utf-8"))
    cards = [n for n in data["nodes"] if n["type"] == "text"]

    table_rows_checked = 0
    for c in cards:
        for line in c["text"].splitlines():
            s = line.strip()
            if s.startswith("|") and s.endswith("|") and "[[" in s:
                table_rows_checked += 1
                # Nenhum wikilink em linha de tabela pode ter pipe sem escape
                assert re.search(r"\[\[[^\]\\]+\|", s) is None, f"Pipe sem escape em {c['id']}: {s}"
                assert "\\|" in s, f"Alias escapado ausente em {c['id']}: {s}"

                # Extrai alias exibido e garante ausência de parêntese aberto ou pontuação solta antes de …
                for alias in re.findall(r"\[\[[^\]\\]+\\\|([^\]]+)\]\]", s):
                    assert alias.count("(") == alias.count(")"), f"Parêntese desbalanceado: {alias}"
                    assert not re.search(r"[/+&·.,;:\-\(]…$", alias), f"Pontuação solta antes de …: {alias}"

    assert table_rows_checked >= 40


def test_simulation_ignores_stale_broken_links_and_handles_many_feedbacks(tmp_vault: Path):
    _write_md(
        tmp_vault,
        "03_Aprendizados/Regra_Real.md",
        "---\ntype: aprendizado\nweight: 0.9\nconfidence: 0.95\n---\n# Aprendizado — Regra Real\n",
    )
    _write_md(
        tmp_vault,
        "10_Simulacoes/Sim_Com_Link_Antigo.md",
        "---\ntype: simulacao\nverdict: APROVAR\nscore: 88.5\n---\n# Simulação — Empresa X\n\n- [[Regra_Real]]\n- [[Nota_Que_Nao_Existe]]\n",
    )
    for i in range(1, 11):
        _write_md(
            tmp_vault,
            f"08_Feedback/FB_{i:02d}.md",
            f"---\ntype: feedback\nweight: 0.5\nstatus: registrado\n---\n# Feedback — Candidatura {i:02d}\n",
        )

    stats = bc.build_canvas(tmp_vault)
    assert stats["linked_files"] == 12
    data = json.loads((tmp_vault / bc.CANVAS_FILENAME).read_text(encoding="utf-8"))
    by_id = {n["id"]: n for n in data["nodes"]}
    sim_card = by_id["card_sim_Sim_Com_Link_Antigo"]
    assert "[[Regra_Real|" in sim_card["text"]
    assert "Nota_Que_Nao_Existe" not in sim_card["text"]
    # Mesmo com 10 feedbacks, a legenda não é esticada em excesso com vazio morto
    assert by_id["card_legenda"]["height"] <= 380
