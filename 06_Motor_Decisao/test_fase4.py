"""Testes da Fase 4 (Fundação): seed_vault seguro, ZAEDRO_VAULT, migrate-vault, persona/core.md e gerar_adaptadores."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import build_canvas as bc
import gerar_adaptadores as ga
import seed_vault as sv
import vault_io as vio
import zaedro_brain as zb

HERE = Path(__file__).parent


@pytest.fixture
def tmp_dir(tmp_path: Path) -> Path:
    d = tmp_path / "f4"
    d.mkdir()
    return d


def _make_persona_vault(root: Path, *, status: str = "rascunho", trust: str = "agent", version: str = "0.1.0") -> Path:
    """Cria um cofre mínimo contendo uma persona/core.md válida com status/trust configuráveis."""
    real_core = (zb.VAULT / "persona" / "core.md").read_text(encoding="utf-8")
    text = re.sub(r"(?m)^status: .*$", f"status: {status}", real_core)
    text = re.sub(r"(?m)^trust: .*$", f"trust: {trust}", text)
    text = re.sub(r"(?m)^version: .*$", f"version: {version}", text)
    p = root / "persona" / "core.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return root


# ============================== seed_vault seguro ==============================

def test_seed_vault_does_not_overwrite_by_default_and_overwrites_only_with_flag(tmp_dir: Path):
    # Primeiro seed popula o cofre vazio
    res1 = sv.seed_vault(vault=tmp_dir)
    assert res1["created"] > 0
    assert res1["skipped"] == 0

    timing = tmp_dir / "03_Aprendizados" / "Timing_Primeiras_24h.md"
    original_w = zb.parse_frontmatter(timing.read_text(encoding="utf-8"))["weight"]
    zb.recalibrate_node(timing, "recusa", learning_rate=0.30)
    recalibrated_w = zb.parse_frontmatter(timing.read_text(encoding="utf-8"))["weight"]
    assert recalibrated_w != pytest.approx(original_w)

    # Chamada padrão (sem --overwrite) NÃO sobrescreve notas existentes
    sv.main(["--vault", str(tmp_dir)])
    assert zb.parse_frontmatter(timing.read_text(encoding="utf-8"))["weight"] == pytest.approx(recalibrated_w)

    # Com --overwrite explícito, sobrescreve e restaura o peso da semente
    sv.main(["--vault", str(tmp_dir), "--overwrite"])
    assert zb.parse_frontmatter(timing.read_text(encoding="utf-8"))["weight"] == pytest.approx(original_w)


# ============================== ZAEDRO_VAULT env ==============================

def test_resolve_vault_uses_env_and_cli_precedence(tmp_dir: Path, monkeypatch):
    env_vault = tmp_dir / "env_vault"
    cli_vault = tmp_dir / "cli_vault"
    monkeypatch.setenv("ZAEDRO_VAULT", str(env_vault))
    assert vio.resolve_vault() == env_vault
    assert vio.resolve_vault(cli_vault) == cli_vault

    # seed_vault.main sem --vault usa ZAEDRO_VAULT
    sv.main([])
    assert (env_vault / "01_Dominios" / "Campanha_Emprego.md").exists()

    # build_canvas.main sem --vault usa ZAEDRO_VAULT
    assert bc.main([]) == 0
    assert (env_vault / bc.CANVAS_FILENAME).exists()


# ============================== migrate-vault + novos campos ==============================

def test_migrate_vault_adds_phase4_fields_and_is_idempotent(tmp_dir: Path):
    sv.seed_vault(vault=tmp_dir)
    # Adiciona uma persona em rascunho para garantir que trust: agent é preservado
    _make_persona_vault(tmp_dir, status="rascunho", trust="agent")

    res1 = zb.migrate_vault(tmp_dir)
    assert res1["yaml_violations"] == {}
    assert len(res1["metadata_updated"]) > 0

    # 2ª execução deve ser 100% idempotente (nenhuma nota reescrita)
    res2 = zb.migrate_vault(tmp_dir)
    assert res2["yaml_violations"] == {}
    assert res2["typed_links_updated"] == []
    assert res2["metadata_updated"] == []

    # Verifica defaults nas notas existentes
    apren = zb.parse_frontmatter((tmp_dir / "03_Aprendizados" / "Timing_Primeiras_24h.md").read_text(encoding="utf-8"))
    for field in vio.PHASE4_FRONTMATTER_FIELDS:
        assert field in apren, f"Campo ausente: {field}"
    assert apren["trust"] == "verified"
    assert apren["valid_from"] == apren["updated"]
    assert apren["derived"] == "false"

    # Comunidade: derived: true
    com = zb.parse_frontmatter((tmp_dir / "11_Comunidades" / "Comunidade_Funil_Vagas.md").read_text(encoding="utf-8"))
    assert com["derived"] == "true"

    # Feedback existente: trust: verified até o usuário confirmar
    fb = zb.parse_frontmatter((tmp_dir / "08_Feedback" / "Feedback_LEVTY_Confirmacao_Ativa.md").read_text(encoding="utf-8"))
    assert fb["trust"] == "verified"

    # Persona em rascunho: preserva trust: agent
    persona = zb.parse_frontmatter((tmp_dir / "persona" / "core.md").read_text(encoding="utf-8"))
    assert persona["trust"] == "agent"
    assert persona["status"] == "rascunho"


def test_collect_labeled_feedback_trains_only_on_trust_user(tmp_dir: Path):
    fv = [0.8, 1.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0, 0.5]
    for i, trust_level in enumerate(("user", "verified", "agent", "external")):
        fields = {
            "type": "feedback",
            "layer": "feedback",
            "status": "registrado",
            "outcome": "entrevista",
            "label": 1,
            "trust": trust_level,
            "weight": 0.667,
            "confidence": 1.0,
            "propensity": 0.8,
            "feature_schema": zb.FEATURE_SCHEMA,
            "updated": "2026-12-18",
        }
        text = "\n".join(vio.frontmatter_lines(fields, {"feature_vector": fv, "tags": ["feedback"]}))
        vio.write_note(tmp_dir / "08_Feedback" / f"FB_{i}_{trust_level}.md", text + f"\n# FB {trust_level}\n")

    X, y, w = zb.collect_labeled_feedback(zb.load_graph(tmp_dir))
    assert len(X) == 1
    assert y == [1]
    assert len(w) == 1


# ============================== persona/core.md ==============================

def test_real_persona_meets_spec_constraints():
    persona = ga.load_persona(zb.VAULT)
    assert persona["status"] == "aprovado"
    assert persona["trust"] == "user"
    assert persona["approved"] is True
    assert len(persona["text"].splitlines()) < 200
    assert len(persona["path"].read_bytes()) < 24_000
    for tag in ga.REQUIRED_SECTIONS:
        assert tag in persona["sections"]
    # Sem palavras em MAIÚSCULAS para dar ênfase
    for forbidden in ("CRITICAL", "MUST", "PROIBIDO", "NUNCA", "SEMPRE"):
        assert re.search(rf"\b{forbidden}\b", persona["text"]) is None


# ============================== gerar_adaptadores.py ==============================

def test_generator_refuses_install_when_persona_is_draft(tmp_dir: Path):
    vault = _make_persona_vault(tmp_dir / "vault", status="rascunho", trust="agent")
    fake_home = tmp_dir / "home"
    fake_home.mkdir()

    rc = ga.main(["--vault", str(vault), "--home", str(fake_home)])
    assert rc == 1
    assert list(fake_home.rglob("*")) == []


def test_generator_preserves_text_outside_markers_byte_for_byte_and_creates_backup(tmp_dir: Path):
    vault = _make_persona_vault(tmp_dir / "vault", status="aprovado", trust="user")
    fake_home = tmp_dir / "home"

    # Prepara ~/.claude/CLAUDE.md com CRLF e bloco ai-memory (deve ficar idêntico byte a byte)
    claude_md = fake_home / ".claude" / "CLAUDE.md"
    claude_md.parent.mkdir(parents=True, exist_ok=True)
    ai_mem_block = (
        "<!-- ai-memory:start -->\r\n"
        "## Long-term memory (ai-memory)\r\n"
        "Conteúdo original do ai-memory.\r\n"
        "<!-- ai-memory:end -->\r\n"
    ).encode("utf-8")
    claude_md.write_bytes(ai_mem_block)

    # Prepara skill kaedro para provar que nunca é tocada
    kaedro_skill = fake_home / ".gemini" / "config" / "skills" / "kaedro" / "SKILL.md"
    kaedro_skill.parent.mkdir(parents=True, exist_ok=True)
    kaedro_original = b"---\nname: kaedro\n---\n# Kaedro intacto\n"
    kaedro_skill.write_bytes(kaedro_original)

    rc = ga.main(["--vault", str(vault), "--home", str(fake_home)])
    assert rc == 0

    # Texto fora dos marcadores preservado byte a byte (incluindo CRLF)
    after_bytes = claude_md.read_bytes()
    assert after_bytes.startswith(ai_mem_block)
    assert ga.MARKER_START.encode("utf-8") in after_bytes
    assert ga.MARKER_END.encode("utf-8") in after_bytes

    # Backup .bak-AAAAMMDD-HHMMSS criado para o arquivo existente modificado
    backups = list(claude_md.parent.glob("CLAUDE.md.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == ai_mem_block

    # Skill kaedro intocada
    assert kaedro_skill.read_bytes() == kaedro_original

    # Nenhum symlink criado
    for f in fake_home.rglob("*"):
        assert not f.is_symlink()


def test_generator_is_idempotent_and_check_detects_manual_edit_and_persona_change(tmp_dir: Path):
    vault = _make_persona_vault(tmp_dir / "vault", status="aprovado", trust="user")
    preview = tmp_dir / "preview"

    # 1ª geração em dry-run
    assert ga.main(["--vault", str(vault), "--dry-run", "--out", str(preview)]) == 0
    snapshot1 = {p.relative_to(preview): p.read_bytes() for p in preview.rglob("*") if p.is_file()}
    assert len(snapshot1) == 4

    # 2ª geração idempotente
    res2 = ga.apply_adapters(vault, dry_run=True, out_dir=preview)
    assert all(not ad["changed"] for ad in res2["adapters"])
    snapshot2 = {p.relative_to(preview): p.read_bytes() for p in preview.rglob("*") if p.is_file()}
    assert snapshot1 == snapshot2

    # --check passa quando íntegro
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 0

    # Edição manual em um adaptador -> --check sai com código 1
    style_path = preview / ".claude" / "output-styles" / "zaedro.md"
    style_path.write_text(
        style_path.read_text(encoding="utf-8").replace("Tom e Voz", "Tom Editado Manualmente"),
        encoding="utf-8",
    )
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 1

    # Reaplica para restaurar integridade -> --check volta a 0
    assert ga.main(["--vault", str(vault), "--dry-run", "--out", str(preview)]) == 0
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 0

    # Mudança na persona canônica -> --check detecta divergência e sai com código 1
    core = vault / "persona" / "core.md"
    core.write_text(core.read_text(encoding="utf-8").replace("version: 0.1.0", "version: 0.2.0"), encoding="utf-8")
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 1


def test_claude_adapters_have_no_duplicate_persona_sections_and_cover_all(tmp_dir: Path):
    vault = _make_persona_vault(tmp_dir / "vault", status="aprovado", trust="user")
    preview = tmp_dir / "preview"
    fake_home = tmp_dir / "home"
    fake_home.mkdir()
    assert ga.main(["--vault", str(vault), "--dry-run", "--out", str(preview), "--home", str(fake_home)]) == 0

    persona = ga.load_persona(vault)
    rendered = {ad["id"]: ad for ad in ga.render_adapters(persona, vault)}

    claude_ids = [ad_id for ad_id in rendered if ad_id.startswith("claude_")]
    assert len(claude_ids) == 2

    owners_by_section: dict[str, list[str]] = {}
    counts_by_section: dict[str, int] = {tag: 0 for tag in ga.REQUIRED_SECTIONS}
    for ad_id in claude_ids:
        disk_text = (preview / rendered[ad_id]["rel_path"]).read_text(encoding="utf-8")
        for tag in ga.REQUIRED_SECTIONS:
            open_count = disk_text.count(f"<{tag}>")
            close_count = disk_text.count(f"</{tag}>")
            assert open_count == close_count
            counts_by_section[tag] += open_count
            if open_count > 0:
                owners_by_section.setdefault(tag, []).append(ad_id)

    duplicates = {tag: owners for tag, owners in owners_by_section.items() if len(owners) > 1}
    assert duplicates == {}, f"Seções XML da persona duplicadas no Claude Code: {duplicates}"
    assert all(c == 1 for c in counts_by_section.values()), f"Contagem inválida de seções no Claude Code: {counts_by_section}"

    assert {t for t, o in owners_by_section.items() if o == ["claude_md"]} == {
        "identity",
        "values",
        "hard_rules",
        "self_identification",
    }
    assert {t for t, o in owners_by_section.items() if o == ["claude_output_style"]} == {
        "tone_and_verbosity",
        "examples",
    }
    assert set(owners_by_section.keys()) == set(ga.REQUIRED_SECTIONS)
    assert "keep-coding-instructions: true" in rendered["claude_output_style"]["prefix"]

    # No agy, AGENTS.md continua sendo o único portador de todas as seções XML
    agy_agents = (preview / rendered["agy_global_agents"]["rel_path"]).read_text(encoding="utf-8")
    agy_skill = (preview / rendered["agy_zaedro_skill"]["rel_path"]).read_text(encoding="utf-8")
    for tag in ga.REQUIRED_SECTIONS:
        assert agy_agents.count(f"<{tag}>") == 1
        assert f"<{tag}>" not in agy_skill


def test_generator_refuses_partial_approval(tmp_dir: Path):
    for status, trust in (("aprovado", "agent"), ("rascunho", "user")):
        vault = _make_persona_vault(tmp_dir / f"v_{status}_{trust}", status=status, trust=trust)
        fake_home = tmp_dir / f"h_{status}_{trust}"
        fake_home.mkdir()
        assert ga.main(["--vault", str(vault), "--home", str(fake_home)]) == 1
        assert list(fake_home.rglob("*")) == []


def test_managed_file_frontmatter_and_trailing_edits_detected_and_repaired(tmp_dir: Path):
    vault = _make_persona_vault(tmp_dir / "vault", status="aprovado", trust="user")
    preview = tmp_dir / "preview"
    fake_home = tmp_dir / "home"
    fake_home.mkdir()

    assert ga.main(["--vault", str(vault), "--dry-run", "--out", str(preview), "--home", str(fake_home)]) == 0
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 0

    # Edição manual no frontmatter do output style (fora dos marcadores zaedro)
    style = preview / ".claude" / "output-styles" / "zaedro.md"
    style.write_text(
        style.read_text(encoding="utf-8").replace("keep-coding-instructions: true", "keep-coding-instructions: false"),
        encoding="utf-8",
    )
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 1

    # Reexecutar o gerador restaura o frontmatter canônico
    assert ga.main(["--vault", str(vault), "--dry-run", "--out", str(preview), "--home", str(fake_home)]) == 0
    assert "keep-coding-instructions: true" in style.read_text(encoding="utf-8")
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 0

    # Texto extra após <!-- zaedro:end --> em arquivo gerenciado também é detectado e reparado
    skill = preview / ".gemini" / "config" / "skills" / "zaedro" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8") + "\n# Edição manual indevida\n", encoding="utf-8")
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 1
    assert ga.main(["--vault", str(vault), "--dry-run", "--out", str(preview), "--home", str(fake_home)]) == 0
    assert "Edição manual indevida" not in skill.read_text(encoding="utf-8")
    assert ga.main(["--vault", str(vault), "--check", "--out", str(preview)]) == 0


def test_dry_run_writes_all_adapters_even_when_home_already_up_to_date(tmp_dir: Path):
    vault = _make_persona_vault(tmp_dir / "vault", status="aprovado", trust="user")
    fake_home = tmp_dir / "home"
    fake_home.mkdir()

    assert ga.main(["--vault", str(vault), "--home", str(fake_home)]) == 0

    fresh_preview = tmp_dir / "fresh_preview"
    assert ga.main(["--vault", str(vault), "--dry-run", "--out", str(fresh_preview), "--home", str(fake_home)]) == 0
    assert ga.main(["--vault", str(vault), "--check", "--out", str(fresh_preview)]) == 0
    assert len([p for p in fresh_preview.rglob("*") if p.is_file()]) == 4


def test_generator_preserves_mixed_eol_bytes_outside_markers(tmp_dir: Path):
    vault = _make_persona_vault(tmp_dir / "vault", status="aprovado", trust="user")
    fake_home = tmp_dir / "home"
    claude_md = fake_home / ".claude" / "CLAUDE.md"
    claude_md.parent.mkdir(parents=True, exist_ok=True)
    mixed_prefix = (
        b"# Header CRLF\r\n"
        b"<!-- ai-memory:start -->\n"
        b"Bloco LF preservado byte a byte.\n"
        b"<!-- ai-memory:end -->\n"
    )
    claude_md.write_bytes(mixed_prefix)

    assert ga.main(["--vault", str(vault), "--home", str(fake_home)]) == 0
    assert claude_md.read_bytes().startswith(mixed_prefix)
