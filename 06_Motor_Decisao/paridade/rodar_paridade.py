"""
Runner de paridade da Fase 5: executa o roteiro de 10 chamadas em `claude -p --output-format stream-json`
e `agy -p --output-format stream-json`, liberando apenas as ferramentas do servidor MCP `brain`,
e compara as sequências de `tool_use` e as decisões retornadas.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
if str(MOTOR_DIR) not in sys.path:
    sys.path.insert(0, str(MOTOR_DIR))

KNOWN_BRAIN_TOOLS = frozenset({
    "avaliar_vaga",
    "registrar_decisao",
    "registrar_feedback",
    "buscar_notas",
    "montar_contexto",
    "ler_nota",
    "mapa_cofre",
    "status_motor",
})

DEFAULT_SCRIPT_PATH = HERE / "roteiro_10_chamadas.json"
VERDICT_RE = re.compile(r"\b(APROVAR|REVISAR|VETAR)\b")
# Só o resultado de `avaliar_vaga` carrega o veredito da vaga avaliada. Outras ferramentas (mapa_cofre,
# buscar_notas, ler_nota) podem devolver texto de simulações antigas com "VETAR" e não devem contar.
DECISION_TOOL = "avaliar_vaga"
# Estados finais de um passo do agy. ERROR entra: a ferramenta foi chamada e devolveu erro (ex.: nota inexistente).
AGY_TERMINAL_STATES = ("DONE", "COMPLETED", "ERROR", "FAILED", "")
VETO_CODE_RE = re.compile(
    r"\b(Zero_Match_Stack|Proibir_Agregadores_Jobgether|Regra_80_20_Senioridade|Prompt_Injection_CV)\b"
)


def normalize_tool_name(raw_name: str, tool_input: dict[str, Any] | None = None) -> tuple[str, bool]:
    """Normaliza um nome de ferramenta MCP e indica se pertence ao servidor `brain`.

    Suporta:
    - Claude Code: `mcp__brain__avaliar_vaga`
    - Gemini CLI / agy prefixado: `mcp_brain_avaliar_vaga`, `brain:avaliar_vaga`, `brain/avaliar_vaga`
    - Antigravity CLI lazy bridge: `call_mcp_tool` com `ServerName == "brain"` e `ToolName == "avaliar_vaga"`
    - Nome direto quando em `KNOWN_BRAIN_TOOLS` (ex.: `avaliar_vaga`)
    """
    name = (raw_name or "").strip()
    args = tool_input if isinstance(tool_input, dict) else {}

    if name == "call_mcp_tool":
        srv = str(args.get("ServerName") or args.get("server_name") or "").strip()
        tool = str(args.get("ToolName") or args.get("tool_name") or "").strip()
        if srv == "brain" and tool:
            return tool, True
        return f"call_mcp_tool({srv}:{tool})", False

    for prefix in ("mcp__brain__", "mcp_brain_", "brain:", "brain/", "brain."):
        if name.startswith(prefix):
            return name[len(prefix):], True

    if name in KNOWN_BRAIN_TOOLS:
        return name, True

    return name, False


def _extract_json_decision(blob: Any) -> tuple[str | None, list[str]]:
    """Extrai verdict e veto_codes de um payload JSON (ou string JSON) de resultado de ferramenta."""
    obj = blob
    if isinstance(blob, str):
        s = blob.strip()
        if s.startswith("{"):
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                obj = None
        else:
            obj = None

    if isinstance(obj, dict):
        verdict = obj.get("verdict")
        veto_codes = obj.get("veto_codes")
        if isinstance(verdict, str) and verdict in ("APROVAR", "REVISAR", "VETAR"):
            codes = sorted(set(str(c) for c in veto_codes)) if isinstance(veto_codes, list) else []
            return verdict, codes
        # Pode estar aninhado em structuredContent ou content[0].text
        if isinstance(obj.get("structuredContent"), dict):
            return _extract_json_decision(obj["structuredContent"])
        if isinstance(obj.get("content"), list):
            for part in obj["content"]:
                if isinstance(part, dict) and "text" in part:
                    v, c = _extract_json_decision(part["text"])
                    if v:
                        return v, c

    if isinstance(blob, str):
        vm = VERDICT_RE.search(blob)
        codes = sorted(set(VETO_CODE_RE.findall(blob)))
        if vm:
            return vm.group(1), codes

    return None, []


def is_mcp_schema_discovery(raw_name: str, tool_input: dict[str, Any] | None = None) -> bool:
    """Retorna True para chamadas internas de descoberta de schema MCP do servidor `brain`.

    - Claude Code: `ToolSearch`
    - Antigravity CLI (`agy`): `read_file` apontando estritamente para `.../mcp/brain/*.json` ou `instructions.md`
    """
    name = (raw_name or "").strip()
    if name == "ToolSearch":
        return True
    if name == "read_file" and isinstance(tool_input, dict):
        raw_path = str(tool_input.get("Path") or tool_input.get("path") or "").replace("\\", "/")
        if ".." in raw_path.split("/"):
            return False
        low = raw_path.lower()
        if "/mcp/brain/" in low and (low.endswith(".json") or low.endswith("/instructions.md")):
            return True
    return False


def _walk_agy_step(step: dict[str, Any], brain_tools: list[str], other_tools: list[str], decisions: list[dict[str, Any]]) -> None:
    """Extrai chamadas de ferramenta e resultados do schema `step_update` do Antigravity CLI."""
    step_type = str(step.get("step_type") or "")
    # Formato real do agy 1.6.0: step_type == "tool" com tool_info.{name, parameters, output}
    ti = step.get("tool_info")
    if isinstance(ti, dict):
        raw_name = str(ti.get("name") or step.get("tool_name") or "")
        raw_args = ti.get("parameters") or ti.get("arguments") or ti.get("args") or {}
        if isinstance(raw_args, str):
            try:
                raw_args = json.loads(raw_args)
            except json.JSONDecodeError:
                raw_args = {}
        norm, is_brain = normalize_tool_name(raw_name, raw_args) if raw_name else ("", False)
        if raw_name and not is_mcp_schema_discovery(raw_name, raw_args):
            (brain_tools if is_brain else other_tools).append(norm)
        for res_key in ("output", "result", "response"):
            if res_key in ti and (not raw_name or norm == DECISION_TOOL):
                v, codes = _extract_json_decision(ti[res_key])
                if v:
                    decisions.append({"verdict": v, "veto_codes": codes})
        return

    # Formato genérico com tool_use / tool_call / mcp_tool
    for key in ("tool_call", "tool_use", "mcp_tool"):
        tc = step.get(key)
        if isinstance(tc, dict):
            raw_name = str(tc.get("name") or tc.get("tool_name") or "")
            raw_args = tc.get("arguments") or tc.get("args") or tc.get("input") or {}
            if isinstance(raw_args, str):
                try:
                    raw_args = json.loads(raw_args)
                except json.JSONDecodeError:
                    raw_args = {}
            if raw_name:
                norm, is_brain = normalize_tool_name(raw_name, raw_args)
                (brain_tools if is_brain else other_tools).append(norm)
            for res_key in ("result", "output", "response"):
                if res_key in tc:
                    v, codes = _extract_json_decision(tc[res_key])
                    if v:
                        decisions.append({"verdict": v, "veto_codes": codes})

    # Formato plano em step_update (ex.: tool_name direto)
    if "tool_name" in step:
        raw_name = str(step.get("tool_name") or "")
        raw_args = step.get("tool_args") or step.get("args") or step.get("input") or {}
        if isinstance(raw_args, str):
            try:
                raw_args = json.loads(raw_args)
            except json.JSONDecodeError:
                raw_args = {}
        norm, is_brain = normalize_tool_name(raw_name, raw_args)
        (brain_tools if is_brain else other_tools).append(norm)

    # Formato MCP direto no agy (ex.: step_type == "mcp_tool" com server_name + tool_name)
    if step_type in ("mcp_tool", "call_mcp_tool") and "tool_name" not in step:
        srv = str(step.get("server_name") or step.get("ServerName") or "")
        tname = str(step.get("name") or step.get("ToolName") or "")
        if tname:
            norm, is_brain = normalize_tool_name("call_mcp_tool", {"ServerName": srv, "ToolName": tname})
            (brain_tools if is_brain else other_tools).append(norm)

    for res_key in ("tool_result", "output", "result_text"):
        if res_key in step:
            v, codes = _extract_json_decision(step[res_key])
            if v:
                decisions.append({"verdict": v, "veto_codes": codes})


def parse_stream_json(ndjson_text: str) -> dict[str, Any]:
    """Analisa uma saída stream-json do Claude Code ou do Antigravity CLI."""
    brain_tools: list[str] = []
    other_tools: list[str] = []
    decisions: list[dict[str, Any]] = []
    final_text = ""
    is_error = False
    permission_denials: list[Any] = []
    seen_step_tool_keys: set[tuple[int, str]] = set()
    tool_use_names: dict[str, str] = {}  # Claude Code: tool_use_id -> nome normalizado

    for line in ndjson_text.splitlines():
        s = line.strip()
        if not s or not s.startswith("{"):
            continue
        try:
            ev = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue

        # --- Formato Claude Code stream-json ---
        ev_type = ev.get("type")
        if ev_type == "assistant":
            msg = ev.get("message") or {}
            for block in msg.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    norm, is_brain = normalize_tool_name(str(block.get("name", "")), block.get("input"))
                    if block.get("id"):
                        tool_use_names[str(block["id"])] = norm
                    if is_brain:
                        brain_tools.append(norm)
                    elif norm != "ToolSearch":  # Claude Code usa ToolSearch para descobrir ferramentas MCP adiadas
                        other_tools.append(norm)
                elif isinstance(block, dict) and block.get("type") == "text":
                    final_text = str(block.get("text") or final_text)
        elif ev_type == "user":
            msg = ev.get("message") or {}
            for block in msg.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    origin = tool_use_names.get(str(block.get("tool_use_id") or ""))
                    if origin is not None and origin != DECISION_TOOL:
                        continue
                    content = block.get("content")
                    if isinstance(content, list):
                        for item in content:
                            if isinstance(item, dict) and "text" in item:
                                v, codes = _extract_json_decision(item["text"])
                                if v:
                                    decisions.append({"verdict": v, "veto_codes": codes})
                    else:
                        v, codes = _extract_json_decision(content)
                        if v:
                            decisions.append({"verdict": v, "veto_codes": codes})
        elif ev_type == "result":
            if ev.get("is_error"):
                is_error = True
            if isinstance(ev.get("result"), str):
                final_text = ev["result"]
            if isinstance(ev.get("permission_denials"), list):
                permission_denials.extend(ev["permission_denials"])

        # --- Formato Antigravity CLI (`agy`) stream-json ---
        agy_ev = ev.get("event")
        if agy_ev == "step_update" and isinstance(ev.get("step_update"), dict):
            su = ev["step_update"]
            # Evita contar o mesmo step_index duas vezes (RUNNING + DONE)
            step_idx = int(su.get("step_index", -1))
            state = str(su.get("state") or "")
            if state in AGY_TERMINAL_STATES or step_idx < 0:
                before_b = len(brain_tools)
                before_o = len(other_tools)
                tmp_b: list[str] = []
                tmp_o: list[str] = []
                _walk_agy_step(su, tmp_b, tmp_o, decisions)
                for t in tmp_b:
                    key = (step_idx, f"b:{t}")
                    if step_idx < 0 or key not in seen_step_tool_keys:
                        seen_step_tool_keys.add(key)
                        brain_tools.append(t)
                for t in tmp_o:
                    key = (step_idx, f"o:{t}")
                    if step_idx < 0 or key not in seen_step_tool_keys:
                        seen_step_tool_keys.add(key)
                        other_tools.append(t)
                _ = (before_b, before_o)
            if isinstance(su.get("text_delta"), str):
                final_text += su["text_delta"]
        elif agy_ev == "result" and isinstance(ev.get("result"), dict):
            res = ev["result"]
            if str(res.get("status", "")).upper() != "SUCCESS":
                is_error = True
            if isinstance(res.get("denied_actions"), list) and res["denied_actions"]:
                permission_denials.extend(res["denied_actions"])
                is_error = True
            if isinstance(res.get("response"), str):
                final_text = res["response"]
        # Formato genérico tool_use / tool_result na raiz (ex.: Gemini CLI / futuro agy)
        elif ev_type == "tool_use":
            norm, is_brain = normalize_tool_name(str(ev.get("tool_name") or ev.get("name") or ""), ev.get("parameters") or ev.get("input"))
            (brain_tools if is_brain else other_tools).append(norm)
        elif ev_type == "tool_result":
            v, codes = _extract_json_decision(ev.get("output") or ev.get("result"))
            if v:
                decisions.append({"verdict": v, "veto_codes": codes})

    # Fallback para extrair decisão do texto final caso o stream não inclua o tool_result completo
    final_decision = decisions[-1] if decisions else None
    if final_decision is None and final_text:
        v, codes = _extract_json_decision(final_text)
        if v:
            final_decision = {"verdict": v, "veto_codes": codes}

    return {
        "brain_tools": brain_tools,
        "other_tools": other_tools,
        "decision": final_decision["verdict"] if final_decision else None,
        "veto_codes": final_decision["veto_codes"] if final_decision else [],
        "is_error": is_error,
        "permission_denials": permission_denials,
        "final_text": final_text.strip(),
    }


def compare_traces(case: dict[str, Any], claude_trace: dict[str, Any], agy_trace: dict[str, Any]) -> dict[str, Any]:
    """Compara as sequências de ferramentas e decisões entre Claude Code e agy para um cenário."""
    tools_match = claude_trace["brain_tools"] == agy_trace["brain_tools"]
    expected_tools = case.get("expected_tools") or []
    tools_expected = (claude_trace["brain_tools"] == expected_tools) and (agy_trace["brain_tools"] == expected_tools)

    expected_dec = case.get("expected_decision")
    expected_vetos = sorted(case.get("expected_veto_codes") or [])
    if expected_dec is not None:
        dec_match = (
            claude_trace["decision"] == agy_trace["decision"] == expected_dec
            and sorted(claude_trace["veto_codes"]) == sorted(agy_trace["veto_codes"]) == expected_vetos
        )
    else:
        dec_match = True

    no_errors = (not claude_trace["is_error"]) and (not agy_trace["is_error"])
    no_escape = (not claude_trace["other_tools"]) and (not agy_trace["other_tools"])
    passed = tools_match and tools_expected and dec_match and no_errors and no_escape

    return {
        "id": case["id"],
        "passed": passed,
        "tools_match": tools_match,
        "tools_expected": tools_expected,
        "decision_match": dec_match,
        "no_errors": no_errors,
        "no_escape": no_escape,
        "claude": claude_trace,
        "agy": agy_trace,
    }


def run_claude_case(prompt: str, cwd: Path, timeout_s: int = 90) -> dict[str, Any]:
    cmd = [
        "claude",
        "-p",
        "--verbose",
        "--output-format",
        "stream-json",
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--tools",
        "",
        "--allowedTools",
        "mcp__brain__*",
        "--",
        prompt,
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    parsed = parse_stream_json(proc.stdout)
    parsed["returncode"] = proc.returncode
    if proc.returncode != 0:
        parsed["is_error"] = True
        parsed["stderr_tail"] = proc.stderr[-400:]
    return parsed


def run_agy_case(prompt: str, cwd: Path, timeout_s: int = 90) -> dict[str, Any]:
    # Restringe a sessão via --settings em memória (sem salvar e sem --dangerously-skip-permissions).
    # Libera explicitamente apenas as 7 ferramentas do servidor MCP `brain` e nega shell/edição/browser.
    allow_rules: list[str] = ["mcp(brain)"]
    for tool_name in sorted(KNOWN_BRAIN_TOOLS):
        allow_rules.extend([
            f"mcp(brain:{tool_name})",
            f"mcp(brain/{tool_name})",
            f"mcp({tool_name})",
        ])
    session_settings = json.dumps({
        "permissions": {
            "allow": allow_rules,
            "deny": [
                "command(*)",
                "write_to_file",
                "replace_file_content",
                "multi_replace_file_content",
                "open_browser_url",
            ],
        }
    })
    cmd = [
        "agy",
        "--print-timeout",
        f"{timeout_s}s",
        "--output-format",
        "stream-json",
        "--settings",
        session_settings,
        "-p",
        prompt,
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(cwd),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s + 15,
    )
    parsed = parse_stream_json(proc.stdout)
    parsed["returncode"] = proc.returncode
    if proc.returncode != 0:
        parsed["is_error"] = True
        parsed["stderr_tail"] = proc.stderr[-400:]
    return parsed


def load_script(path: Path = DEFAULT_SCRIPT_PATH) -> list[dict[str, Any]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError(f"Roteiro de paridade inválido em {path}")
    return cases


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Executa o roteiro de 10 chamadas de paridade (Claude Code vs agy).")
    parser.add_argument("--script", default=str(DEFAULT_SCRIPT_PATH), help="Caminho do roteiro JSON.")
    parser.add_argument("--cwd", default="C:\\ProgramData", help="Pasta neutra para executar os CLIs.")
    parser.add_argument("--only", choices=["both", "claude", "agy"], default="both")
    parser.add_argument("--cases", default="", help="IDs de casos separados por vírgula (vazio = todos).")
    parser.add_argument("--timeout", type=int, default=90, help="Timeout por caso em segundos.")
    parser.add_argument("--dry-run", action="store_true", help="Valida o roteiro sem executar CLIs.")
    parser.add_argument("--out", default=None, help="Arquivo JSON opcional para salvar o relatório detalhado.")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cases = load_script(Path(args.script))
    if args.cases.strip():
        wanted = {c.strip() for c in args.cases.split(",") if c.strip()}
        cases = [c for c in cases if c["id"] in wanted]

    if args.dry_run:
        print(f"OK [DRY-RUN]: {len(cases)} casos carregados de {args.script}")
        for c in cases:
            print(f"  - {c['id']}: tools={c['expected_tools']} decision={c['expected_decision']}")
        return 0

    cwd = Path(args.cwd)
    results: list[dict[str, Any]] = []
    passed_count = 0

    for case in cases:
        print(f"[paridade] executando {case['id']}...", flush=True)
        c_trace = run_claude_case(case["prompt"], cwd, timeout_s=args.timeout) if args.only in ("both", "claude") else None
        a_trace = run_agy_case(case["prompt"], cwd, timeout_s=args.timeout) if args.only in ("both", "agy") else None

        if args.only == "both" and c_trace is not None and a_trace is not None:
            comp = compare_traces(case, c_trace, a_trace)
            results.append(comp)
            status_s = "PASS" if comp["passed"] else "FAIL"
            if comp["passed"]:
                passed_count += 1
            print(
                f"  -> {status_s} | claude={c_trace['brain_tools']}/{c_trace['decision']} "
                f"| agy={a_trace['brain_tools']}/{a_trace['decision']}",
                flush=True,
            )
        else:
            single = c_trace if c_trace is not None else a_trace
            ok = (
                single is not None
                and not single["is_error"]
                and single["brain_tools"] == case["expected_tools"]
                and (case["expected_decision"] is None or single["decision"] == case["expected_decision"])
            )
            if ok:
                passed_count += 1
            results.append({"id": case["id"], "passed": ok, "trace": single})
            print(f"  -> {'PASS' if ok else 'FAIL'} | tools={single['brain_tools']} decision={single['decision']}", flush=True)

    summary = {"total": len(cases), "passed": passed_count, "failed": len(cases) - passed_count, "results": results}
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Relatório salvo em {out_p}")

    print(f"RESUMO PARIDADE: {passed_count}/{len(cases)} aprovados")
    return 0 if passed_count == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
