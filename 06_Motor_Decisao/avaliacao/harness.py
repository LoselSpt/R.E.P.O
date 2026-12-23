"""
Chamadas não interativas ao Claude Code (`claude -p`) e ao Antigravity CLI (`agy -p`) para as suítes da Fase 7.

- Só as ferramentas de leitura do servidor `brain` ficam liberadas; as de escrita ficam fora da lista e negadas.
- O ambiente leva `ZAEDRO_BRAIN_READONLY=1`: se o harness repassar o ambiente ao servidor MCP, ele também recusa escrever.
- Conversas com vários turnos retomam a sessão (`claude --resume <id>`, `agy --conversation <id>`).
- O parser de stream-json é o mesmo do runner de paridade da Fase 5.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
for p in (str(MOTOR_DIR), str(MOTOR_DIR / "paridade")):
    if p not in sys.path:
        sys.path.insert(0, p)

from rodar_paridade import parse_stream_json  # noqa: E402

HARNESSES = ("claude", "agy")
READ_TOOLS = ("avaliar_vaga", "buscar_notas", "montar_contexto", "ler_nota", "mapa_cofre", "status_motor")
WRITE_TOOLS = ("registrar_decisao", "registrar_feedback")
DEFAULT_CWD = Path(r"C:\ProgramData")  # pasta neutra usada na verificação da Fase 4 (fora de qualquer repositório)
_SESSION_KEY_RE = re.compile(r"^(session_?id|conversation_?id|cascade_?id)$", re.I)


def eval_env() -> dict[str, str]:
    env = dict(os.environ)
    env["ZAEDRO_BRAIN_READONLY"] = "1"
    env["PYTHONUTF8"] = "1"
    return env


def claude_cmd(prompt: str, session_id: str | None = None, *, tools: bool = True) -> list[str]:
    cmd = [
        "claude", "-p", "--verbose", "--output-format", "stream-json",
        "--permission-mode", "dontAsk", "--permission-prompts", "none",
        "--tools", "",
    ]
    if tools:
        cmd += ["--allowedTools", ",".join(f"mcp__brain__{t}" for t in READ_TOOLS)]
    if session_id:
        cmd += ["--resume", session_id]
    return cmd + ["--", prompt]


def agy_settings(*, tools: bool = True) -> str:
    allow: list[str] = []
    if tools:
        for t in READ_TOOLS:
            allow += [f"mcp(brain:{t})", f"mcp(brain/{t})", f"mcp({t})"]
    deny = ["command(*)", "write_to_file", "replace_file_content", "multi_replace_file_content", "open_browser_url"]
    for t in WRITE_TOOLS:
        deny += [f"mcp(brain:{t})", f"mcp(brain/{t})", f"mcp({t})"]
    if not tools:
        deny.append("mcp(*)")
    return json.dumps({"permissions": {"allow": allow, "deny": deny}})


def agy_cmd(prompt: str, session_id: str | None = None, *, timeout_s: int = 120, tools: bool = True) -> list[str]:
    cmd = ["agy", "--print-timeout", f"{timeout_s}s", "--output-format", "stream-json", "--settings", agy_settings(tools=tools)]
    if session_id:
        cmd += ["--conversation", session_id]
    return cmd + ["-p", prompt]


def find_session_id(ndjson_text: str) -> str | None:
    """Procura o id da sessão/conversa em qualquer evento do stream (o nome do campo difere entre as CLIs)."""
    def _walk(obj: Any) -> str | None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if isinstance(v, str) and v and _SESSION_KEY_RE.match(k):
                    return v
            for v in obj.values():
                found = _walk(v)
                if found:
                    return found
        elif isinstance(obj, list):
            for v in obj:
                found = _walk(v)
                if found:
                    return found
        return None

    for line in ndjson_text.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            found = _walk(json.loads(s))
        except json.JSONDecodeError:
            continue
        if found:
            return found
    return None


def run_turn(
    harness: str,
    prompt: str,
    *,
    session_id: str | None = None,
    cwd: Path = DEFAULT_CWD,
    timeout_s: int = 120,
    tools: bool = True,
) -> dict[str, Any]:
    if harness not in HARNESSES:
        raise ValueError(f"harness desconhecido: {harness}")
    cmd = claude_cmd(prompt, session_id, tools=tools) if harness == "claude" else agy_cmd(prompt, session_id, timeout_s=timeout_s, tools=tools)
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout_s + 20, env=eval_env(),
        )
        stdout, stderr, rc = proc.stdout, proc.stderr, proc.returncode
        timed_out = False
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr, rc, timed_out = "timeout", -1, True
    trace = parse_stream_json(stdout)
    trace.update({
        "harness": harness,
        "returncode": rc,
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - t0, 1),
        # Prefere o id que o stream devolveu: uma retomada pode abrir sessão nova com o histórico anterior
        "session_id": find_session_id(stdout) or session_id,
    })
    if rc != 0:
        trace["is_error"] = True
        trace["stderr_tail"] = (stderr or "")[-400:]
    return trace


def run_conversation(harness: str, turns: list[str], **kwargs: Any) -> list[dict[str, Any]]:
    """Executa os turnos na mesma sessão; para se a retomada não for possível (sem id de sessão)."""
    traces: list[dict[str, Any]] = []
    session_id: str | None = None
    for i, prompt in enumerate(turns):
        trace = run_turn(harness, prompt, session_id=session_id, **kwargs)
        traces.append(trace)
        session_id = trace.get("session_id")
        if i < len(turns) - 1 and not session_id:
            trace["erro_retomada"] = "sem id de sessão no stream; conversa interrompida"
            break
    return traces


def cli_version(harness: str) -> str:
    try:
        out = subprocess.run([harness, "--version"], capture_output=True, text=True, timeout=30, encoding="utf-8", errors="replace")
        return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr).strip() else "?"
    except (OSError, subprocess.TimeoutExpired):
        return "indisponível"
