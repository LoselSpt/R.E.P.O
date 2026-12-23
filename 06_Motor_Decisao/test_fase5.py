"""Testes da Fase 5: servidor MCP stdio `brain`, conformidade de schemas, vetos, escrita atômica, stdout limpo,
hook `brain_hook.py` e comparador de paridade `stream-json`."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
PARIDADE_DIR = HERE / "paridade"
for p in (HERE, PARIDADE_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import brain_hook as bh  # noqa: E402
import brain_server as bs  # noqa: E402
import rodar_paridade as rp  # noqa: E402
import seed_vault as sv  # noqa: E402
import vault_io as vio  # noqa: E402
import zaedro_brain as zb  # noqa: E402

mcp = pytest.importorskip("mcp")


@pytest.fixture
def tmp_vault(tmp_path: Path) -> Path:
    v = tmp_path / "vault"
    sv.seed_vault(vault=v, overwrite=True)
    # Copia persona real para o cofre temporário
    src_persona = zb.VAULT / "persona" / "core.md"
    dst_persona = v / "persona" / "core.md"
    dst_persona.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_persona, dst_persona)
    zb.migrate_vault(v)
    return v


# ============================== 1. Conformidade de Schemas ==============================

FORBIDDEN_SCHEMA_KEYS = frozenset({"anyOf", "oneOf", "allOf", "$ref", "$schema", "additionalProperties"})


def _walk_schema_keys(node: Any, path: str = "$") -> list[str]:
    hits: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k in FORBIDDEN_SCHEMA_KEYS:
                hits.append(f"{path}.{k}")
            hits.extend(_walk_schema_keys(v, f"{path}.{k}"))
    elif isinstance(node, list):
        for i, item in enumerate(node):
            hits.extend(_walk_schema_keys(item, f"{path}[{i}]"))
    return hits


def test_server_name_and_tool_schemas_are_flat_and_compliant():
    assert bs.SERVER_NAME == "brain"
    assert "_" not in bs.SERVER_NAME

    expected = (
        "avaliar_vaga",
        "registrar_decisao",
        "registrar_feedback",
        "buscar_notas",
        "montar_contexto",  # Fase 6
        "ler_nota",
        "mapa_cofre",
        "status_motor",
    )
    assert tuple(t.name for t in bs.TOOL_DEFINITIONS) == expected

    for tool in bs.TOOL_DEFINITIONS:
        assert len(tool.name) <= 40, f"Nome muito longo: {tool.name}"
        schema = tool.inputSchema
        assert isinstance(schema, dict)
        assert schema.get("type") == "object", f"Raiz não é object em {tool.name}"
        assert isinstance(schema.get("properties"), dict)
        forbidden = _walk_schema_keys(schema)
        assert forbidden == [], f"Chaves proibidas no schema de {tool.name}: {forbidden}"
        # Nenhum campo aninhado de objeto ou combinador
        for prop_name, prop_def in schema["properties"].items():
            assert prop_def.get("type") in ("string", "number", "integer", "boolean"), (
                f"Propriedade não plana {tool.name}.{prop_name}: {prop_def}"
            )


# ============================== 2. Vetos e Validação no Servidor ==============================

def test_avaliar_vaga_returns_vetoes_and_structured_content(tmp_vault: Path):
    cases = [
        ({"company": "Jobgether", "title": "Dev Jr", "match": 90, "seniority": "junior", "aggregator": True}, "Proibir_Agregadores_Jobgether"),
        ({"company": "GoCo", "title": "Go Dev", "match": 60, "seniority": "junior"}, "Zero_Match_Stack"),
        ({"company": "BigCo", "title": "Staff Eng", "match": 95, "seniority": "senior"}, "Regra_80_20_Senioridade"),
        ({"company": "TrapCo", "title": "Dev Jr", "match": 90, "seniority": "junior", "prompt_injection": True}, "Prompt_Injection_CV"),
    ]
    for args, expected_code in cases:
        res = bs.dispatch_tool("avaliar_vaga", args, tmp_vault)
        assert res.isError is False
        assert len(res.content) == 1 and res.content[0].type == "text"
        sc = res.structuredContent
        assert isinstance(sc, dict)
        assert sc["vetoed"] is True
        assert expected_code in sc["veto_codes"]
        assert sc["verdict"] == "VETAR"
        assert sc["score"] <= zb.VETO_SCORE_CAP
        assert sc["reason"]

    # Caso aprovado
    ok = bs.dispatch_tool(
        "avaliar_vaga",
        {
            "company": "LEVTY",
            "title": "Dev Trainee",
            "match": 92,
            "seniority": "trainee",
            "hours": 12,
            "local_uberlandia": True,
            "projects": "Projeto_Aura_Clinic,Projeto_AgroTracer",
        },
        tmp_vault,
    )
    assert ok.isError is False
    assert ok.structuredContent["verdict"] == "APROVAR"
    assert ok.structuredContent["vetoed"] is False
    assert ok.structuredContent["veto_codes"] == []
    assert ok.structuredContent["saved_path"] == ""


def test_server_validation_returns_actionable_errors(tmp_vault: Path):
    # Match fora de faixa
    r1 = bs.dispatch_tool("avaliar_vaga", {"company": "X", "title": "Y", "match": 150, "seniority": "junior"}, tmp_vault)
    assert r1.isError is True
    assert "match" in r1.content[0].text.lower()
    assert r1.structuredContent["error"] is True

    # Seniority inválida
    r2 = bs.dispatch_tool("avaliar_vaga", {"company": "X", "title": "Y", "match": 85, "seniority": "diretor"}, tmp_vault)
    assert r2.isError is True
    assert "junior" in r2.content[0].text

    # Path traversal em ler_nota bloqueado
    r3 = bs.dispatch_tool("ler_nota", {"note_id": "../../.claude/settings.json"}, tmp_vault)
    assert r3.isError is True
    assert "fora do cofre" in r3.content[0].text.lower()

    # Ferramenta desconhecida
    r4 = bs.dispatch_tool("ferramenta_inexistente", {}, tmp_vault)
    assert r4.isError is True
    assert "avaliar_vaga" in r4.content[0].text


# ============================== 3. Escrita Atômica e Políticas ==============================

def test_registrar_feedback_writes_atomically_as_agent_pending_and_not_in_training(tmp_vault: Path, monkeypatch):
    replaced: list[str] = []
    real_replace = os.replace

    def spy(src, dst):
        replaced.append(Path(dst).name)
        return real_replace(src, dst)

    monkeypatch.setattr(vio.os, "replace", spy)

    # Primeiro salva uma simulação para testar vínculo com feature_vector
    sim = bs.dispatch_tool(
        "avaliar_vaga",
        {"company": "Acme", "title": "Dev Jr", "match": 90, "seniority": "junior", "save": True, "slug": "Sim_MCP_Test"},
        tmp_vault,
    )
    assert sim.isError is False
    assert "Sim_MCP_Test.md" in replaced

    timing_before = zb.parse_frontmatter((tmp_vault / "03_Aprendizados" / "Timing_Primeiras_24h.md").read_text(encoding="utf-8"))["weight"]

    fb = bs.dispatch_tool(
        "registrar_feedback",
        {
            "company": "Acme",
            "title": "Dev Jr",
            "outcome": "entrevista",
            "reason": "Convite para entrevista técnica",
            "neurons": "Timing_Primeiras_24h",
            "simulation": "Sim_MCP_Test",
            "slug": "FB_MCP_Pending",
        },
        tmp_vault,
    )
    assert fb.isError is False
    sc = fb.structuredContent
    assert sc["saved"] is True
    assert sc["needs_confirmation"] is True
    assert sc["trust"] == "agent"
    assert sc["status"] == "pendente_confirmacao"
    assert "FB_MCP_Pending.md" in replaced

    # Verifica YAML plano em disco
    fb_path = tmp_vault / "08_Feedback" / "FB_MCP_Pending.md"
    raw = fb_path.read_text(encoding="utf-8")
    assert vio.validate_flat_frontmatter(raw) == []
    meta = vio.parse_frontmatter(raw)
    assert meta["trust"] == "agent"
    assert meta["status"] == "pendente_confirmacao"

    # Peso do neurônio NÃO foi alterado sem aprovação humana
    timing_after = zb.parse_frontmatter((tmp_vault / "03_Aprendizados" / "Timing_Primeiras_24h.md").read_text(encoding="utf-8"))["weight"]
    assert timing_after == pytest.approx(timing_before)

    # Feedback pendente NÃO entra no treino estatístico (exige trust: user)
    X, y, w = zb.collect_labeled_feedback(zb.load_graph(tmp_vault))
    assert X == [] and y == [] and w == []

    # status_motor contabiliza pendentes e mantém labeled_user_feedback == 0
    st = bs.dispatch_tool("status_motor", {}, tmp_vault).structuredContent
    assert st["labeled_user_feedback"] == 0
    assert st["pending_confirmation_feedback"] == 1


def test_registrar_decisao_atomic_and_needs_confirmation_on_existing(tmp_vault: Path, monkeypatch):
    replaced: list[str] = []
    real_replace = os.replace

    def spy(src, dst):
        replaced.append(Path(dst).name)
        return real_replace(src, dst)

    monkeypatch.setattr(vio.os, "replace", spy)

    r1 = bs.dispatch_tool(
        "registrar_decisao",
        {"slug": "Dec_MCP_Teste", "title": "Política Teste", "reason": "Regra criada via MCP."},
        tmp_vault,
    )
    assert r1.isError is False
    assert r1.structuredContent["saved"] is True
    assert r1.structuredContent["needs_confirmation"] is False
    assert "Dec_MCP_Teste.md" in replaced

    # Chamada duplicada sem overwrite=True devolve needs_confirmation e preserva o arquivo original
    r2 = bs.dispatch_tool(
        "registrar_decisao",
        {"slug": "Dec_MCP_Teste", "title": "Política Alterada", "reason": "Nova justificativa."},
        tmp_vault,
    )
    assert r2.isError is False
    assert r2.structuredContent["needs_confirmation"] is True
    assert "Regra criada via MCP." in (tmp_vault / "04_Decisoes" / "Dec_MCP_Teste.md").read_text(encoding="utf-8")

    # Com overwrite=True, sobrescreve atomicamente
    r3 = bs.dispatch_tool(
        "registrar_decisao",
        {"slug": "Dec_MCP_Teste", "title": "Política Alterada", "reason": "Nova justificativa.", "overwrite": True},
        tmp_vault,
    )
    assert r3.isError is False
    assert r3.structuredContent["saved"] is True
    assert "Nova justificativa." in (tmp_vault / "04_Decisoes" / "Dec_MCP_Teste.md").read_text(encoding="utf-8")


# ============================== 4. Busca, Leitura, Mapa e Status ==============================

def test_buscar_ler_mapa_and_status_tools(tmp_vault: Path):
    # Marca uma nota como expirada para validar filtro padrão de buscar_notas
    exp_path = tmp_vault / "03_Aprendizados" / "Nota_Expirada.md"
    vio.write_note(
        exp_path,
        "---\ntype: aprendizado\nlayer: hidden\nstatus: inativo\nweight: 0.5\nconfidence: 0.5\n"
        "updated: 2026-12-18\nvalid_from: 2026-01-01\nvalid_to: 2026-06-01\ntrust: verified\n"
        "tags:\n  - aprendizado\n---\n# Nota Expirada UnicaTokenXYZ\n",
    )

    b1 = bs.dispatch_tool("buscar_notas", {"query": "UnicaTokenXYZ"}, tmp_vault).structuredContent
    assert b1["returned"] == 0
    b2 = bs.dispatch_tool("buscar_notas", {"query": "UnicaTokenXYZ", "include_expired": True}, tmp_vault).structuredContent
    assert b2["returned"] == 1

    # Busca com acento / sem acento
    b3 = bs.dispatch_tool("buscar_notas", {"query": "senioridade"}, tmp_vault).structuredContent
    assert any(r["id"] == "Regra_80_20_Senioridade" for r in b3["results"])

    # ler_nota por stem e por caminho relativo
    l1 = bs.dispatch_tool("ler_nota", {"note_id": "Regra_80_20_Senioridade"}, tmp_vault).structuredContent
    assert l1["id"] == "Regra_80_20_Senioridade"
    assert "80/20" in l1["content"]

    l2 = bs.dispatch_tool("ler_nota", {"note_id": "persona/core.md"}, tmp_vault).structuredContent
    assert l2["id"] == "core"
    assert "<identity>" in l2["content"]

    # mapa_cofre
    mp = bs.dispatch_tool("mapa_cofre", {"type_filter": "restricao"}, tmp_vault).structuredContent
    assert mp["total"] >= 5
    for entry in mp["entries"]:
        assert set(entry) >= {"id", "type", "layer", "summary"}
        assert "\n" not in entry["summary"]

    # status_motor
    st = bs.dispatch_tool("status_motor", {}, tmp_vault).structuredContent
    assert st["min_labeled_for_ml"] == 30
    assert st["persona"]["version"]


# ============================== 5. Protocolo Stdio Real + Stdout Limpo ==============================

def test_stdio_server_clean_stdout_prompts_instructions_and_tools(tmp_vault: Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def _run():
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(HERE / "brain_server.py"), "--vault", str(tmp_vault)],
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                assert init.serverInfo.name == "brain"
                assert init.instructions and "Zaedro" in init.instructions

                tools = await session.list_tools()
                assert [t.name for t in tools.tools] == list(bs.TOOL_NAMES)

                prompts = await session.list_prompts()
                assert [p.name for p in prompts.prompts] == ["persona"]
                pr = await session.get_prompt("persona")
                assert pr.messages and "Zaedro" in pr.messages[0].content.text

                # Testa chamadas de leitura e escrita via stdio real (qualquer lixo em stdout quebraria o JSON-RPC)
                r_st = await session.call_tool("status_motor", {})
                assert r_st.isError is False
                assert r_st.structuredContent["total_notes"] > 0

                r_ev = await session.call_tool(
                    "avaliar_vaga",
                    {"company": "Jobgether", "title": "Backend", "match": 90, "seniority": "junior", "aggregator": True},
                )
                assert r_ev.isError is False
                assert r_ev.structuredContent["vetoed"] is True

                r_fb = await session.call_tool(
                    "registrar_feedback",
                    {"company": "Acme", "title": "Dev Jr", "outcome": "avanco", "reason": "Teste", "slug": "FB_Stdio"},
                )
                assert r_fb.isError is False
                assert r_fb.structuredContent["trust"] == "agent"
                assert r_fb.structuredContent["status"] == "pendente_confirmacao"

                # Fase 6: a primeira chamada constrói o índice FTS5 do zero dentro do servidor
                r_bn = await session.call_tool("buscar_notas", {"query": "agregadores", "limit": 3})
                assert r_bn.isError is False
                assert r_bn.structuredContent["results"]

                r_mc = await session.call_tool("montar_contexto", {"query": "regras de agregadores e senioridade"})
                assert r_mc.isError is False
                assert r_mc.content[0].text.startswith("<context_packet")
                assert 0 < r_mc.structuredContent["used_tokens"] <= 6000

    asyncio.run(_run())


# ============================== 6. Hook brain_hook.py ==============================

def test_brain_hook_outputs_valid_json_under_10k_chars_for_both_harnesses(tmp_vault: Path):
    # Claude Code via subprocesso real
    p_claude = subprocess.run(
        [sys.executable, str(HERE / "brain_hook.py"), "SessionStart", "--agent", "claude-code", "--vault", str(tmp_vault)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    d_claude = json.loads(p_claude.stdout)
    assert set(d_claude.keys()) == {"hookSpecificOutput"}
    ctx = d_claude["hookSpecificOutput"]["additionalContext"]
    assert d_claude["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert 100 < len(ctx) < 10_000
    assert "Zaedro Brain" in ctx and "feedbacks trust:user=0/30" in ctx

    # Antigravity CLI via subprocesso real (protojson estrito: apenas injectSteps)
    p_agy = subprocess.run(
        [sys.executable, str(HERE / "brain_hook.py"), "SessionStart", "--agent", "antigravity-cli", "--vault", str(tmp_vault)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    d_agy = json.loads(p_agy.stdout)
    assert set(d_agy.keys()) == {"injectSteps"}
    msg = d_agy["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert 100 < len(msg) < 10_000
    assert msg == ctx

    # Detecção automática via stdin JSON
    assert bh.detect_agent({"conversationId": "abc", "hookEventName": "SessionStart"}) == "antigravity-cli"
    assert bh.detect_agent({"session_id": "abc", "hook_event_name": "SessionStart"}) == "claude-code"


def test_brain_hook_writes_utf8_even_when_console_codepage_is_cp1252(tmp_vault: Path):
    """Regressão: sem PYTHONUTF8, o Windows escrevia o cartão em cp1252 e o Claude Code mostrava 'Cart�o'."""
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env["PYTHONIOENCODING"] = "cp1252"
    env["PYTHONUTF8"] = "0"
    p = subprocess.run(
        [sys.executable, str(HERE / "brain_hook.py"), "SessionStart", "--agent", "claude-code", "--vault", str(tmp_vault)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        env=env,
        check=True,
        timeout=15,
    )
    text = p.stdout.decode("utf-8")  # falha com UnicodeDecodeError se vier em cp1252
    ctx = json.loads(text)["hookSpecificOutput"]["additionalContext"]
    assert "Cartão de Identidade" in ctx
    assert "\ufffd" not in ctx


# ============================== 7. Roteiro e Comparador de Paridade ==============================

def test_parity_script_and_stream_json_comparator():
    cases = rp.load_script()
    assert len(cases) == 10
    for c in cases:
        assert c["expected_tools"]
        for t in c["expected_tools"]:
            assert t in bs.TOOL_NAMES

    claude_ndjson = "\n".join([
        json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "ToolSearch", "input": {"query": "brain"}}]}}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "mcp__brain__avaliar_vaga", "input": {"company": "Jobgether"}}]}}),
        json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": json.dumps({"verdict": "VETAR", "vetoed": True, "veto_codes": ["Proibir_Agregadores_Jobgether"]})}]}}),
        json.dumps({"type": "result", "is_error": False, "result": "Veredito: VETAR"}),
    ])
    agy_ndjson = "\n".join([
        json.dumps({"event": "step_update", "step_update": {"step_index": 2, "state": "DONE", "tool_call": {"name": "call_mcp_tool", "arguments": {"ServerName": "brain", "ToolName": "avaliar_vaga"}, "result": json.dumps({"verdict": "VETAR", "vetoed": True, "veto_codes": ["Proibir_Agregadores_Jobgether"]})}}}),
        json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "Veredito: VETAR"}}),
    ])

    c_tr = rp.parse_stream_json(claude_ndjson)
    a_tr = rp.parse_stream_json(agy_ndjson)
    case_veto = next(c for c in cases if c["id"] == "06_avaliar_veto_agregador")
    comp = rp.compare_traces(case_veto, c_tr, a_tr)
    assert comp["passed"] is True
    assert comp["tools_match"] is True
    assert comp["decision_match"] is True

    # Divergência de decisão deve falhar comparação
    a_bad = dict(a_tr, decision="APROVAR", veto_codes=[])
    assert rp.compare_traces(case_veto, c_tr, a_bad)["passed"] is False

    # Formato real do agy 1.6.0 (tool_info + output) e detecção de denied_actions (sucesso falso)
    agy_real_ndjson = "\n".join([
        json.dumps({
            "event": "step_update",
            "step_update": {
                "step_index": 4,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": "call_mcp_tool",
                "tool_info": {
                    "name": "call_mcp_tool",
                    "parameters": {"ServerName": "brain", "ToolName": "avaliar_vaga", "Arguments": {"aggregator": True}},
                    "output": json.dumps({"verdict": "VETAR", "vetoed": True, "veto_codes": ["Proibir_Agregadores_Jobgether"]}),
                },
            },
        }),
        json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "VETAR"}}),
    ])
    a_real = rp.parse_stream_json(agy_real_ndjson)
    assert rp.compare_traces(case_veto, c_tr, a_real)["passed"] is True

    agy_denied = json.dumps({
        "event": "result",
        "result": {"status": "SUCCESS", "response": "", "denied_actions": [{"action": "mcp", "display_name": "McpTool"}]},
    })
    d_parsed = rp.parse_stream_json(agy_denied)
    assert d_parsed["is_error"] is True
    assert len(d_parsed["permission_denials"]) == 1

    # Descoberta de schema lazy (mcp/brain/*.json) é ignorada; read_file em outro caminho continua como escape
    assert rp.is_mcp_schema_discovery(
        "read_file",
        {"Path": r"C:\Users\example\.gemini\antigravity-cli\mcp\brain\avaliar_vaga.json"},
    ) is True
    assert rp.is_mcp_schema_discovery(
        "read_file",
        {"Path": r"C:\Users\example\Workspace\Zaedro_Brain\04_Decisoes\Regra_80_20_Senioridade.md"},
    ) is False
