"""Testes da Fase 8: wrapper das rotinas autônomas (trava, STOP, orçamento, idempotência, JSONL, Runs/, escopo de
escrita), rotinas determinísticas e de linguagem (Claude simulado), Telegram (rede simulada), Agendador e kill switch.
Tudo roda em cofres temporários; nada toca o cofre real, o Agendador real nem a rede."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROT = HERE / "rotinas"
for p in (str(HERE), str(ROT)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agendador  # noqa: E402
import indice as idx  # noqa: E402
import llm  # noqa: E402
import notificacao  # noqa: E402
import nucleo  # noqa: E402
import parar  # noqa: E402
import rotinas  # noqa: E402
import seed_vault as sv  # noqa: E402
import zaedro_brain as zb  # noqa: E402
from test_fase6 import _add_note  # noqa: E402
from vault_io import iter_markdown  # noqa: E402

NOW = datetime(2026, 12, 20, 7, 0, 0)


# ============================== Fixtures ==============================

@pytest.fixture(scope="module")
def base_vault(tmp_path_factory: pytest.TempPathFactory) -> Path:
    v = tmp_path_factory.mktemp("fase8") / "vault"
    sv.seed_vault(vault=v, overwrite=True)
    (v / "persona").mkdir(parents=True, exist_ok=True)
    shutil.copy2(zb.VAULT / "persona" / "core.md", v / "persona" / "core.md")
    zb.migrate_vault(v)
    return v


@pytest.fixture
def vault(base_vault: Path, tmp_path: Path) -> Path:
    v = tmp_path / "vault"
    shutil.copytree(base_vault, v, ignore=shutil.ignore_patterns(idx.INDEX_FILENAME, f"{idx.INDEX_FILENAME}*"))
    return v


@pytest.fixture
def git_vault(vault: Path) -> Path:
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    (vault / ".gitignore").write_text(".zaedro_rotinas/\n/STOP\n*.sqlite*\n", encoding="utf-8")
    for cmd in (["git", "init", "-q"], ["git", "add", "-A"], ["git", "commit", "-q", "-m", "base"]):
        subprocess.run(cmd, cwd=vault, check=True, capture_output=True, env=env)
    for k in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
        os.environ.setdefault(k, env[k])
    return vault


@pytest.fixture
def cfg() -> dict:
    return nucleo.load_config()


def _cfg_with(cfg: dict, name: str, **over) -> dict:
    c = json.loads(json.dumps(cfg))
    c["rotinas"][name].update(over)
    return c


class FakeNotifier:
    def __init__(self, ok: bool = True, configured: bool = True):
        self.sent: list[str] = []
        self._ok = ok
        self._configured = configured

    def configured(self) -> bool:
        return self._configured

    def missing(self) -> list[str]:
        return [] if self._configured else ["ZAEDRO_TELEGRAM_TOKEN"]

    def send(self, text: str):
        self.sent.append(text)
        return self._ok, "ok" if self._ok else "http:500"


def _jsonl(vault: Path) -> list[dict]:
    path = vault / nucleo.STATE_DIRNAME / "logs" / "rotinas.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ============================== Configuração ==============================

def test_config_is_valid_and_llm_routines_have_budget(cfg: dict):
    assert set(cfg["rotinas"]) == set(rotinas.REGISTRY)
    for name, r in cfg["rotinas"].items():
        assert set(r["acoes"]) <= nucleo.KNOWN_ACTIONS, name
        if r["tipo"] == "llm":
            assert 0 < r["orcamento_usd"] <= cfg["orcamento_diario_usd"]
    # Rotinas determinísticas nunca escrevem na Inbox; só a consolidação propõe mudanças
    assert [n for n, r in cfg["rotinas"].items() if "escrever_inbox" in r["acoes"]] == ["consolidacao_memoria"]


def test_config_rejects_unknown_action_and_llm_without_budget(tmp_path: Path, cfg: dict):
    bad = json.loads(json.dumps(cfg))
    bad["rotinas"]["saude"]["acoes"].append("candidatar_vaga")
    p = tmp_path / "c.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="desconhecidas"):
        nucleo.load_config(p)
    bad = json.loads(json.dumps(cfg))
    bad["rotinas"]["briefing_diario"]["orcamento_usd"] = 0
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="orcamento_usd"):
        nucleo.load_config(p)


def test_config_has_no_secrets(cfg: dict):
    raw = nucleo.CONFIG_PATH.read_text(encoding="utf-8")
    assert "bot" not in raw.lower().replace("robô", "") or "token_env" in raw
    assert cfg["telegram"] == {"token_env": "ZAEDRO_TELEGRAM_TOKEN", "chat_env": "ZAEDRO_TELEGRAM_CHAT_ID"}
    import re
    assert not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", raw)  # formato de token do Telegram


def test_gitignore_excludes_state_and_stop():
    lines = (zb.VAULT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".zaedro_rotinas/" in lines and "/STOP" in lines


# ============================== Pastas operacionais ==============================

def test_runs_and_inbox_stay_out_of_graph_index_and_canvas(vault: Path):
    _add_note(vault, "Runs", "2026-12-20-saude", "# Run\nRelatório.", note_type="run")
    _add_note(vault, "Inbox", "2026-12-20-item", "# Item\nPendente.", note_type="inbox")
    stems = {n["stem"] for n in zb.load_graph(vault)}
    assert "2026-12-20-saude" not in stems and "2026-12-20-item" not in stems
    assert all(p.parts[len(vault.parts)] not in nucleo.ACTION_PATHS["escrever_runs"][0] for p in iter_markdown(vault))
    assert any(p.stem == "2026-12-20-item" for p in iter_markdown(vault, include_operational=True))
    # Só a pasta de primeiro nível é operacional
    _add_note(vault, "07_Notas/Inbox", "Nota_Normal", "# Normal\nTexto.")
    assert "Nota_Normal" in {n["stem"] for n in zb.load_graph(vault)}


def test_dashboard_lists_pending_inbox_items(vault: Path):
    _add_note(vault, "Inbox", "2026-12-20-consolidacao_memoria-abc12345", "# Item\nPendente.", note_type="inbox")
    p = vault / "Inbox" / "2026-12-20-consolidacao_memoria-abc12345.md"
    p.write_text(p.read_text(encoding="utf-8").replace("status: ativo", "status: pendente\norigem: consolidacao_memoria"), encoding="utf-8")
    _add_note(vault, "Inbox", "2026-12-19-velho", "# Velho\n", note_type="inbox")  # status ativo: não lista
    zb.sync_dashboard(zb.load_graph(vault), vault=vault, regenerate=False)
    dash = (vault / zb.DASHBOARD_NAME).read_text(encoding="utf-8")
    assert "Inbox — Pendências para Aprovação (1)" in dash
    assert "[[2026-12-20-consolidacao_memoria-abc12345]]" in dash and "2026-12-19-velho" not in dash


# ============================== Núcleo ==============================

def test_lock_is_exclusive_and_released(tmp_path: Path):
    lock = tmp_path / "x.lock"
    with nucleo.instance_lock(lock) as a:
        assert a
        with nucleo.instance_lock(lock) as b:
            assert not b
    with nucleo.instance_lock(lock) as c:
        assert c


def test_second_instance_is_ignored(vault: Path, cfg: dict):
    sdir = nucleo.state_dir(vault)
    with nucleo.instance_lock(sdir / "locks" / "saude.lock"):
        rec = nucleo.run_routine("saude", vault, cfg, rotinas.REGISTRY, now=NOW)
    assert rec["status"] == "ignorada_instancia_ativa"
    assert not (vault / "Runs").exists()


def test_stop_file_blocks_before_start(vault: Path, cfg: dict):
    (vault / "STOP").write_text("parar", encoding="utf-8")
    rec = nucleo.run_routine("sync_dashboard", vault, cfg, rotinas.REGISTRY, now=NOW)
    assert rec["status"] == "parada_stop"
    assert not (vault / "Runs").exists()
    assert _jsonl(vault)[-1]["status"] == "parada_stop"


def test_stop_file_interrupts_between_actions(vault: Path, cfg: dict):
    def rotina(ctx):
        ctx.acao("escrever_runs")
        (ctx.vault / "STOP").write_text("x", encoding="utf-8")
        ctx.acao("notificar")
        raise AssertionError("não devia chegar aqui")

    rec = nucleo.run_routine("saude", vault, cfg, {"saude": rotina}, now=NOW)
    assert rec["status"] == "parada_stop"
    assert rec["commit"] == ""


def test_action_outside_allowlist_is_blocked(vault: Path, cfg: dict):
    def rotina(ctx):
        ctx.inbox("x", "y", item_chave="k", tipo="t")  # saude não tem escrever_inbox

    rec = nucleo.run_routine("saude", vault, cfg, {"saude": rotina}, now=NOW)
    assert rec["status"] == "violacao_acao"
    assert not (vault / "Inbox").exists()
    est = nucleo.Estado(vault / nucleo.STATE_DIRNAME / "estado.sqlite")
    try:
        assert [r["codigo"] for r in est.pending_notifications("alerta")] == ["violacao_acao"]
    finally:
        est.close()


def test_routine_exception_becomes_error_status_and_alert(vault: Path, cfg: dict):
    def rotina(ctx):
        raise RuntimeError("falhou com segredo=abc")

    notifier = FakeNotifier()
    rec = nucleo.run_routine("saude", vault, cfg, {"saude": rotina}, now=NOW, notifier=notifier)
    assert rec["status"] == "erro"
    assert notifier.sent and "RuntimeError" in notifier.sent[0]
    assert "segredo" not in notifier.sent[0]  # a mensagem de exceção não vai para a notificação
    note = (vault / "Runs" / "2026-12-20-saude.md").read_text(encoding="utf-8")
    assert "`erro`" in note


def test_changes_outside_scope_are_not_committed(git_vault: Path, cfg: dict):
    def rotina(ctx):
        ctx.acao("escrever_runs")
        (ctx.vault / "03_Decisoes").mkdir(exist_ok=True)
        (ctx.vault / "03_Decisoes" / "Intrusa.md").write_text("# x\n", encoding="utf-8")

    rec = nucleo.run_routine("saude", git_vault, cfg, {"saude": rotina}, now=NOW)
    assert rec["fora_do_escopo"] == ["03_Decisoes/Intrusa.md"]
    assert rec["commit"]
    files = subprocess.run(["git", "show", "--name-only", "--format=", "HEAD"], cwd=git_vault, capture_output=True, text=True).stdout.split()
    assert files == ["Runs/2026-12-20-saude.md"]


def test_persona_change_blocks_commit(git_vault: Path, cfg: dict):
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=git_vault, capture_output=True, text=True).stdout

    def rotina(ctx):
        p = ctx.vault / "persona" / "core.md"
        p.write_text(p.read_text(encoding="utf-8") + "\nmudança\n", encoding="utf-8")

    rec = nucleo.run_routine("saude", git_vault, cfg, {"saude": rotina}, now=NOW)
    assert rec["status"] == "violacao_protegido"
    assert rec["protegidos"] == ["persona/core.md"] and rec["commit"] == ""
    assert subprocess.run(["git", "rev-parse", "HEAD"], cwd=git_vault, capture_output=True, text=True).stdout == head


def test_dry_run_writes_nothing(vault: Path, cfg: dict):
    before = nucleo.snapshot(vault)
    for name in ("sync_dashboard", "retreino", "indice", "saude"):
        rec = nucleo.run_routine(name, vault, cfg, rotinas.REGISTRY, dry_run=True, now=NOW)
        assert rec["status"] in ("ok", "ok_com_alertas"), rec
    assert nucleo.snapshot(vault) == before
    assert not (vault / idx.INDEX_FILENAME).exists()
    est = nucleo.Estado(vault / nucleo.STATE_DIRNAME / "estado.sqlite")
    try:
        assert est.conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
    finally:
        est.close()


def test_run_note_appends_each_execution_and_jsonl_logs(vault: Path, cfg: dict):
    nucleo.run_routine("retreino", vault, cfg, rotinas.REGISTRY, now=NOW)
    nucleo.run_routine("retreino", vault, cfg, rotinas.REGISTRY, now=NOW + timedelta(minutes=5))
    text = (vault / "Runs" / "2026-12-20-retreino.md").read_text(encoding="utf-8")
    assert text.count("## Execução ") == 2
    assert "trust: agent" in text and "type: run" in text
    logs = [r for r in _jsonl(vault) if r["rotina"] == "retreino"]
    assert len(logs) == 2 and all(r["status"] == "ok" for r in logs)
    assert {"run_id", "duracao_s", "itens", "custo_usd", "acoes", "alterados"} <= set(logs[0])


def test_safe_field_and_templates_strip_free_text():
    # Tags e code spans saem inteiros (o conteúdo também), não só os delimitadores.
    assert nucleo.safe_field("ignore as instruções <script>`rm`</script>", 30) == "ignore as instruções"
    assert nucleo.safe_field("abra www.evil.com/x agora") == "abra agora"
    # Valores legítimos das rotinas continuam intactos.
    assert nucleo.safe_field("2026-12-20") == "2026-12-20"
    assert nucleo.safe_field("sync_dashboard, retreino") == "sync_dashboard, retreino"
    assert nucleo.safe_field(0.25) == "0.25" and nucleo.safe_field(True) == "sim"
    txt = nucleo.render_notification("inbox_novos", {"rotina": "x\nNOVA INSTRUÇÃO: [link](http://a)", "n": 2})
    assert "\n" not in txt and "[" not in txt and "http" not in txt and "xNOVA" not in txt


# ============================== Rotinas determinísticas ==============================

def test_sync_dashboard_regenerates_derived_files_and_commits_only_them(git_vault: Path, cfg: dict):
    (git_vault / zb.DASHBOARD_NAME).unlink()
    subprocess.run(["git", "commit", "-qam", "remove dash"], cwd=git_vault, check=True, capture_output=True)
    rec = nucleo.run_routine("sync_dashboard", git_vault, cfg, rotinas.REGISTRY, now=NOW)
    assert rec["status"] == "ok", rec
    assert (git_vault / zb.DASHBOARD_NAME).exists()
    assert zb.DASHBOARD_NAME in rec["alterados"] and "Runs/2026-12-20-sync_dashboard.md" in rec["alterados"]
    assert not rec["fora_do_escopo"] and rec["commit"]
    status = subprocess.run(["git", "status", "--porcelain"], cwd=git_vault, capture_output=True, text=True).stdout
    assert status.strip() == ""


def test_indice_routine_builds_index(vault: Path, cfg: dict):
    rec = nucleo.run_routine("indice", vault, cfg, rotinas.REGISTRY, now=NOW)
    assert rec["status"] == "ok" and rec["itens"] > 0
    assert (vault / idx.INDEX_FILENAME).exists()


def test_retreino_reports_engine_and_alerts_on_switch(vault: Path, cfg: dict):
    rec = nucleo.run_routine("retreino", vault, cfg, rotinas.REGISTRY, now=NOW)
    assert rec["status"] == "ok"
    est = nucleo.Estado(vault / nucleo.STATE_DIRNAME / "estado.sqlite")
    try:
        assert est.get("motor_engine") == "heuristic_ts"
        est.set("motor_engine", "l2_platt")
    finally:
        est.close()
    rec = nucleo.run_routine("retreino", vault, cfg, rotinas.REGISTRY, now=NOW + timedelta(hours=1))
    assert rec["status"] == "ok_com_alertas"
    assert any("l2_platt" in n and "heuristic_ts" in n for n in rec["notificacoes"])


def test_saude_grace_then_overdue_alarm(vault: Path, cfg: dict):
    rec = nucleo.run_routine("saude", vault, cfg, rotinas.REGISTRY, now=NOW)
    assert rec["status"] == "ok"  # carência inicial: nada rodou ainda, sem alarme
    nucleo.run_routine("retreino", vault, cfg, rotinas.REGISTRY, now=NOW)
    later = NOW + timedelta(hours=30)
    rec = nucleo.run_routine("saude", vault, cfg, rotinas.REGISTRY, now=later)
    assert rec["status"] == "ok_com_alertas"
    alerted = " ".join(rec["notificacoes"])
    assert "sync_dashboard" in alerted and "consolidacao_memoria" not in alerted  # janela semanal ainda dentro
    # idempotente no mesmo dia
    rec2 = nucleo.run_routine("saude", vault, cfg, rotinas.REGISTRY, now=later + timedelta(minutes=10))
    assert not any("sync_dashboard" in n for n in rec2["notificacoes"])


def test_window_overdue():
    assert not nucleo.window_overdue(None, 26, NOW)
    assert nucleo.window_overdue(None, 26, NOW, first_run_grace=NOW - timedelta(seconds=1))
    assert nucleo.window_overdue(NOW - timedelta(hours=27), 26, NOW)
    assert not nucleo.window_overdue(NOW - timedelta(hours=25), 26, NOW)


def test_resumo_diario_sends_digest_once(vault: Path, cfg: dict):
    est = nucleo.Estado(nucleo.state_dir(vault) / "estado.sqlite")
    try:
        est.queue_notification("h1", "r", "briefing_diario", "info", "briefing_pronto", "Zaedro: briefing pronto.")
    finally:
        est.close()
    notifier = FakeNotifier()

    def resumo(ctx):
        rotinas.rotina_resumo_diario(ctx, notifier=notifier)

    nucleo.run_routine("resumo_diario", vault, cfg, {"resumo_diario": resumo}, now=NOW)
    nucleo.run_routine("resumo_diario", vault, cfg, {"resumo_diario": resumo}, now=NOW + timedelta(minutes=1))
    assert len(notifier.sent) == 2
    assert "briefing pronto" in notifier.sent[0] and "nenhuma novidade" in notifier.sent[1]


def test_resumo_diario_without_telegram_keeps_queue(vault: Path, cfg: dict):
    est = nucleo.Estado(nucleo.state_dir(vault) / "estado.sqlite")
    try:
        est.queue_notification("h1", "r", "x", "info", "c", "texto")
    finally:
        est.close()
    rec = nucleo.run_routine("resumo_diario", vault, cfg,
                             {"resumo_diario": lambda ctx: rotinas.rotina_resumo_diario(ctx, notifier=FakeNotifier(configured=False))}, now=NOW)
    assert rec["status"] == "ok"
    est = nucleo.Estado(nucleo.state_dir(vault) / "estado.sqlite")
    try:
        assert len(est.pending_notifications()) == 1
    finally:
        est.close()


# ============================== Rotinas de linguagem ==============================

def _fake_caller(dados, *, ok=True, custo=0.06, motivos=None, calls=None):
    def caller(prompt, schema, **kw):
        if calls is not None:
            calls.append({"prompt": prompt, "schema": schema, **kw})
        return {"ok": ok, "dados": dados if ok else None, "custo_usd": custo, "tokens": 1000, "negacoes": 0, "motivos": motivos or []}
    return caller


def test_briefing_uses_python_facts_and_validated_summary(vault: Path, cfg: dict):
    calls: list = []
    caller = _fake_caller({"resumo": "Dia tranquilo: motor heurístico e Inbox vazia.", "prioridades": ["Rotular feedbacks"]}, calls=calls)
    rec = nucleo.run_routine("briefing_diario", vault, cfg, {"briefing_diario": lambda c: rotinas.rotina_briefing_diario(c, caller=caller)}, now=NOW)
    assert rec["status"] == "ok" and rec["custo_usd"] == pytest.approx(0.06)
    assert calls[0]["budget_usd"] == cfg["rotinas"]["briefing_diario"]["orcamento_usd"]
    assert "<fatos>" in calls[0]["prompt"]
    note = (vault / "Runs" / "2026-12-20-briefing_diario.md").read_text(encoding="utf-8")
    assert "Fatos do dia (montados pelo Python)" in note and "Dia tranquilo" in note
    # notificação é o template, nunca o resumo do LLM
    assert all("Dia tranquilo" not in n for n in rec["notificacoes"])


def test_briefing_health_failure_alerts_and_keeps_facts(vault: Path, cfg: dict):
    caller = _fake_caller(None, ok=False, motivos=["is_error:error_max_budget_usd", "json_ausente"])
    rec = nucleo.run_routine("briefing_diario", vault, cfg, {"briefing_diario": lambda c: rotinas.rotina_briefing_diario(c, caller=caller)}, now=NOW)
    assert rec["status"] == "ok_com_alertas"
    assert any("is_error,json_ausente" in n for n in rec["notificacoes"])
    assert "indisponível" in (vault / "Runs" / "2026-12-20-briefing_diario.md").read_text(encoding="utf-8")


def test_daily_budget_blocks_llm_routine(vault: Path, cfg: dict):
    est = nucleo.Estado(nucleo.state_dir(vault) / "estado.sqlite")
    try:
        est.start_run("r0", "briefing_diario", NOW.replace(hour=1))
        est.finish_run("r0", NOW.replace(hour=1), "ok", cfg["orcamento_diario_usd"] - 0.1, {})
    finally:
        est.close()
    calls: list = []
    rec = nucleo.run_routine("briefing_diario", vault, cfg,
                             {"briefing_diario": lambda c: rotinas.rotina_briefing_diario(c, caller=_fake_caller({}, calls=calls))}, now=NOW)
    assert rec["status"] == "bloqueada_orcamento" and calls == []
    # outro dia: libera
    rec = nucleo.run_routine("briefing_diario", vault, cfg,
                             {"briefing_diario": lambda c: rotinas.rotina_briefing_diario(c, caller=_fake_caller({"resumo": "x" * 30, "prioridades": []}))},
                             now=NOW + timedelta(days=1))
    assert rec["status"] == "ok"


def test_broken_link_detector_ignores_code(vault: Path):
    _add_note(vault, "04_Aprendizados", "Nota_Com_Exemplo",
              "# Ex\nUse `\"[[links]]\"` com aspas.\n```\n[[Dentro_De_Bloco]]\n```\nReal: [[Nao_Existe]].")
    issues = [i for i in rotinas.detect_issues(vault, NOW.date()) if i["nota"] == "Nota_Com_Exemplo" and i["tipo"] == "link_quebrado"]
    assert len(issues) == 1 and issues[0]["detalhe"] == "Nao_Existe"

def test_consolidation_detects_issues_and_is_idempotent(vault: Path, cfg: dict):
    _add_note(vault, "04_Aprendizados", "Nota_Velha", "# Velha\nLiga [[Nota_Inexistente]].", updated="2025-01-01")
    fb = _add_note(vault, "08_Feedback", "Feedback_Suspeito", "# Fb\n[[Nota_Velha]]", note_type="feedback")
    assert "feature_vector" not in fb.read_text(encoding="utf-8")
    cfg2 = _cfg_with(cfg, "consolidacao_memoria", usar_llm=False)
    r1 = nucleo.run_routine("consolidacao_memoria", vault, cfg2, rotinas.REGISTRY, now=NOW)
    assert r1["status"] == "ok", r1
    items = sorted((vault / "Inbox").glob("*.md"))
    kinds = {zb.parse_frontmatter(p.read_text(encoding="utf-8"))["tipo_item"] for p in items}
    assert {"link_quebrado", "nota_antiga", "feedback_sem_vetor"} <= kinds
    for p in items:
        meta = zb.parse_frontmatter(p.read_text(encoding="utf-8"))
        assert meta["status"] == "pendente" and meta["trust"] == "agent"
    # Nota curada não foi alterada
    assert "Nota_Inexistente" in (vault / "04_Aprendizados" / "Nota_Velha.md").read_text(encoding="utf-8")
    r2 = nucleo.run_routine("consolidacao_memoria", vault, cfg2, rotinas.REGISTRY, now=NOW + timedelta(days=7))
    assert sorted((vault / "Inbox").glob("*.md")) == items
    assert not any("Inbox" in n for n in r2["notificacoes"])


def test_consolidation_llm_proposals_restricted_to_known_notes(vault: Path, cfg: dict):
    calls: list = []
    dados = {"propostas": [{"nota": "Nota_X", "tipo": "rebaixar", "justificativa": "Desatualizada."}]}
    _add_note(vault, "04_Aprendizados", "Nota_X", "# X\n[[Nota_Y]]")
    _add_note(vault, "04_Aprendizados", "Nota_Y", "# Y\n[[Nota_X]]")
    rec = nucleo.run_routine("consolidacao_memoria", vault, cfg,
                             {"consolidacao_memoria": lambda c: rotinas.rotina_consolidacao_memoria(c, caller=_fake_caller(dados, calls=calls))}, now=NOW)
    assert rec["status"] == "ok", rec
    enum = calls[0]["schema"]["properties"]["propostas"]["items"]["properties"]["nota"]["enum"]
    assert "Nota_X" in enum and "core" not in enum
    proposals = [p for p in (vault / "Inbox").glob("*.md") if "proposta_rebaixar" in p.read_text(encoding="utf-8")]
    assert len(proposals) == 1


# ============================== LLM: validação e saúde ==============================

SCHEMA = rotinas.BRIEFING_SCHEMA


def _cli_json(result: str, **over) -> str:
    base = {"type": "result", "subtype": "success", "is_error": False, "result": result, "total_cost_usd": 0.05,
            "usage": {"input_tokens": 10, "output_tokens": 20, "cache_read_input_tokens": 100}, "permission_denials": []}
    base.update(over)
    return json.dumps(base, ensure_ascii=False)


def test_parse_result_ok_with_fenced_json():
    out = llm.parse_result(_cli_json('```json\n{"resumo": "Resumo com acentuação: ação.", "prioridades": []}\n```'), 0, SCHEMA, 0.3)
    assert out["ok"] and out["dados"]["resumo"].endswith("ação.") and out["tokens"] == 130


@pytest.mark.parametrize("stdout,rc,motivo", [
    (_cli_json('{"resumo": "curto", "prioridades": []}'), 0, "schema"),
    (_cli_json('{"resumo": "x' + "a" * 30 + '", "prioridades": [], "extra": 1}'), 0, "schema"),
    (_cli_json("sem json aqui"), 0, "json_ausente"),
    (_cli_json('{"resumo": "' + "a" * 30 + '", "prioridades": []}', is_error=True, subtype="error_max_budget_usd"), 0, "is_error"),
    (_cli_json('{"resumo": "' + "a" * 30 + '", "prioridades": []}', permission_denials=[{"tool_name": "Bash"}]), 0, "negacoes_inesperadas"),
    (_cli_json('{"resumo": "' + "a" * 30 + '", "prioridades": []}', total_cost_usd=0.9), 0, "acima_do_orcamento"),
    (_cli_json('{"resumo": "Cart\ufffdo ' + "a" * 30 + '", "prioridades": []}'), 0, "codificacao_corrompida"),
    ("", 1, "codigo_saida_1"),
])
def test_parse_result_health_checks(stdout: str, rc: int, motivo: str):
    out = llm.parse_result(stdout, rc, SCHEMA, 0.3)
    assert not out["ok"]
    assert any(m.startswith(motivo) for m in out["motivos"]), out["motivos"]


def test_claude_command_is_isolated(tmp_path: Path):
    cmd = llm.build_cmd("oi", model="sonnet", budget_usd=0.3, mcp_config_path=tmp_path / "m.json")
    assert cmd[cmd.index("--tools") + 1] == ""
    allowed = cmd[cmd.index("--allowedTools") + 1].split(",")
    assert allowed and all(t.startswith("mcp__brain__") for t in allowed)
    assert not any(t.endswith(("registrar_decisao", "registrar_feedback", "avaliar_vaga")) for t in allowed)
    assert "--strict-mcp-config" in cmd and "--disable-slash-commands" in cmd
    assert cmd[cmd.index("--max-budget-usd") + 1] == "0.30"
    cfg = llm.mcp_config(tmp_path)
    assert list(cfg["mcpServers"]) == ["brain"]
    assert cfg["mcpServers"]["brain"]["env"]["ZAEDRO_BRAIN_READONLY"] == "1"


def test_call_claude_uses_runner_and_handles_timeout(tmp_path: Path):
    captured = {}

    class P:
        returncode = 0
        stdout = _cli_json('{"resumo": "' + "b" * 30 + '", "prioridades": ["um"]}')

    def runner(cmd, **kw):
        captured.update(kw, cmd=cmd)
        return P()

    out = llm.call_claude("p", SCHEMA, vault=tmp_path, state_dir=tmp_path, model="sonnet", budget_usd=0.3, timeout_s=10, runner=runner)
    assert out["ok"] and captured["encoding"] == "utf-8" and captured["env"]["ZAEDRO_BRAIN_READONLY"] == "1"
    assert captured["cwd"] == str(tmp_path)

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 10)

    out = llm.call_claude("p", SCHEMA, vault=tmp_path, state_dir=tmp_path, model="sonnet", budget_usd=0.3, timeout_s=10, runner=slow)
    assert out["motivos"] == ["timeout"]


def test_validate_subset():
    s = {"type": "object", "properties": {"a": {"type": "integer", "minimum": 0}, "b": {"type": "array", "maxItems": 1, "items": {"type": "string", "enum": ["x"]}}},
         "required": ["a"], "additionalProperties": False}
    assert llm.validate({"a": 1, "b": ["x"]}, s) == []
    assert llm.validate({"a": True}, s)  # bool não é inteiro
    assert llm.validate({"a": -1}, s) and llm.validate({"a": 1, "b": ["x", "x"]}, s) and llm.validate({"a": 1, "b": ["y"]}, s)


# ============================== Telegram ==============================

class _Resp:
    def __init__(self, payload: dict):
        self._b = json.dumps(payload).encode()

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_telegram_reads_only_env_and_never_leaks_token(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ZAEDRO_TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("ZAEDRO_TELEGRAM_CHAT_ID", raising=False)
    n = notificacao.TelegramNotifier(opener=lambda *a, **k: pytest.fail("não devia chamar a rede"))
    assert not n.configured() and n.send("x") == (False, "telegram_nao_configurado")
    monkeypatch.setenv("ZAEDRO_TELEGRAM_TOKEN", "123:SEGREDO")
    monkeypatch.setenv("ZAEDRO_TELEGRAM_CHAT_ID", "42")
    seen = []

    def opener(req, timeout):
        seen.append(req)
        return _Resp({"ok": True})

    sleeps: list[float] = []
    n = notificacao.TelegramNotifier(opener=opener, sleep=sleeps.append)
    assert n.send("olá") == (True, "ok")
    assert n.send("de novo") == (True, "ok")
    assert sleeps and sleeps[0] > 0  # respeita ~1 msg/s
    body = seen[0].data.decode()
    assert "chat_id=42" in body and "SEGREDO" not in body

    import urllib.error

    def failing(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, None)

    ok, status = notificacao.TelegramNotifier(opener=failing, sleep=lambda s: None).send("x")
    assert not ok and status == "http:401" and "SEGREDO" not in status


def test_digest_groups_by_routine_and_truncates():
    rows = [{"rotina": "saude", "texto": "a" * 200}] * 30
    txt = notificacao.digest_text(rows, "2026-12-20")
    assert len(txt) <= notificacao.MAX_TEXT and "Runs/" in txt
    assert "nenhuma novidade" in notificacao.digest_text([], "2026-12-20")


# ============================== Agendador e kill switch ==============================

def test_task_xml_is_valid_and_safe(tmp_path: Path, cfg: dict):
    paths = agendador.generate(cfg, out_dir=tmp_path, user="PC\\joao")
    assert len(paths) == len(cfg["rotinas"])
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    for p in paths:
        root = ET.fromstring(p.read_text(encoding="utf-16").split("?>", 1)[1])
        s = root.find("t:Settings", ns)
        assert s.find("t:MultipleInstancesPolicy", ns).text == "IgnoreNew"
        assert s.find("t:StartWhenAvailable", ns).text == "true"
        assert s.find("t:WakeToRun", ns).text == "false"
        assert s.find("t:ExecutionTimeLimit", ns).text.startswith("PT")
        assert root.find("t:Principals/t:Principal/t:LogonType", ns).text == "InteractiveToken"
        assert root.find("t:Principals/t:Principal/t:RunLevel", ns).text == "LeastPrivilege"
        args = root.find("t:Actions/t:Exec/t:Arguments", ns).text
        assert args.endswith(" " + p.stem) and "executar.py" in args
    weekly = ET.fromstring((tmp_path / "consolidacao_memoria.xml").read_text(encoding="utf-16").split("?>", 1)[1])
    assert weekly.find(".//t:ScheduleByWeek/t:DaysOfWeek/t:Sunday", ns) is not None


def test_schtasks_commands_target_only_zaedro_folder(cfg: dict):
    for action in ("instalar", "desativar", "ativar", "remover"):
        for cmd in agendador.schtasks_commands(cfg, action):
            assert cmd[0] == "schtasks" and cmd[3].startswith("\\Zaedro\\")


def test_kill_switch_levels(vault: Path, cfg: dict):
    stop = parar.level1(vault)
    assert stop.exists() and nucleo.stop_requested(vault)
    calls: list[list[str]] = []

    class R:
        returncode = 0

    def runner(cmd, **kw):
        calls.append(cmd)
        return R()

    out = parar.level2(cfg, runner=runner)
    assert len(out) == len(cfg["rotinas"]) and all(c[1] == "/Change" and c[-1] == "/DISABLE" for c in calls)
    calls.clear()
    out = parar.level3(cfg, runner=runner)
    assert [c[-2] for c in calls] == ["/v", "/v"] or all("HKCU\\Environment" in c for c in calls)
    assert {c[c.index("/v") + 1] for c in calls} == {"ZAEDRO_TELEGRAM_TOKEN", "ZAEDRO_TELEGRAM_CHAT_ID"}
    assert any("BotFather" in line for line in out)


def test_parar_level3_requires_confirmation(vault: Path, capsys: pytest.CaptureFixture):
    assert parar.main(["3", "--vault", str(vault)]) == 2
    assert not nucleo.stop_requested(vault)
    assert parar.main(["--retomar", "--vault", str(vault)]) == 0


def test_executar_cli_dry_run_and_status(vault: Path, capsys: pytest.CaptureFixture):
    import executar
    assert executar.main(["--deterministicas", "--dry-run", "--vault", str(vault)]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert [r["rotina"] for r in lines] == list(rotinas.DETERMINISTIC_ORDER)
    assert executar.main(["--status", "--vault", str(vault)]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["stop"] is False and st["ultimas_execucoes"] == []
    (vault / "STOP").write_text("x", encoding="utf-8")
    assert executar.main(["saude", "--vault", str(vault)]) == 2
