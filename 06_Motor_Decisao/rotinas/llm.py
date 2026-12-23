"""
Chamada ao Claude para as rotinas de linguagem (Fase 8).

Isolamento:
- `--strict-mcp-config` com um arquivo que só tem o servidor `brain`, com `ZAEDRO_BRAIN_READONLY=1` no próprio env do
  servidor: a rotina não grava pelo MCP; quem grava é o Python, depois de validar.
- `--tools ""` (sem shell, edição ou web) e `--allowedTools` só com as ferramentas de leitura do brain.
- `--disable-slash-commands`: sem a lista de skills. Medido em 2026-12-20: US$ 0,70 -> 0,06 por chamada (Sonnet).
- `--max-budget-usd` com o orçamento da rotina.

Saúde (as CLIs saem com código 0 mesmo com negações): código de saída, `is_error`, `subtype`, negações, custo,
JSON ausente ou fora do schema e caractere U+FFFD. Não usa `--json-schema`: no Windows o `structured_output` (e às vezes
o `result`) veio com acentos corrompidos; o JSON é pedido no texto final e validado aqui.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
READ_TOOLS = ("buscar_notas", "montar_contexto", "ler_nota", "mapa_cofre", "status_motor")
PYTHON_EXE = MOTOR_DIR / ".venv" / "Scripts" / "python.exe"
SERVER_PY = MOTOR_DIR / "brain_server.py"
_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)


# =============================================================================
# Validador mínimo de JSON Schema (subconjunto usado pelas rotinas)
# =============================================================================

_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,), "array": (list,), "string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,),
}


def validate(obj: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    errs: list[str] = []
    t = schema.get("type")
    if t:
        ok = isinstance(obj, _TYPES[t]) and not (t in ("integer", "number") and isinstance(obj, bool))
        if not ok:
            return [f"{path}: esperado {t}"]
    if "enum" in schema and obj not in schema["enum"]:
        errs.append(f"{path}: valor fora do enum")
    if isinstance(obj, str):
        if len(obj) > schema.get("maxLength", 10**9):
            errs.append(f"{path}: texto acima de {schema['maxLength']} caracteres")
        if len(obj) < schema.get("minLength", 0):
            errs.append(f"{path}: texto abaixo de {schema['minLength']} caracteres")
    if isinstance(obj, (int, float)) and not isinstance(obj, bool):
        if "minimum" in schema and obj < schema["minimum"]:
            errs.append(f"{path}: abaixo do mínimo")
        if "maximum" in schema and obj > schema["maximum"]:
            errs.append(f"{path}: acima do máximo")
    if isinstance(obj, list):
        if len(obj) > schema.get("maxItems", 10**9):
            errs.append(f"{path}: mais de {schema['maxItems']} itens")
        for i, item in enumerate(obj):
            errs += validate(item, schema.get("items", {}), f"{path}[{i}]")
    if isinstance(obj, dict):
        props = schema.get("properties", {})
        for req in schema.get("required", []):
            if req not in obj:
                errs.append(f"{path}.{req}: obrigatório")
        if schema.get("additionalProperties") is False:
            for k in obj:
                if k not in props:
                    errs.append(f"{path}.{k}: campo não permitido")
        for k, sub in props.items():
            if k in obj:
                errs += validate(obj[k], sub, f"{path}.{k}")
    return errs


def extract_json(text: str) -> Any:
    """JSON do texto final: bloco ```json``` ou o primeiro objeto {...} balanceado."""
    m = _JSON_BLOCK_RE.search(text or "")
    if m:
        return json.loads(m.group(1))
    start = (text or "").find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return json.loads(text[start: i + 1])
        start = text.find("{", start + 1)
    raise ValueError("nenhum objeto JSON no texto")


# =============================================================================
# Chamada
# =============================================================================

def mcp_config(vault: Path) -> dict[str, Any]:
    return {"mcpServers": {"brain": {
        "type": "stdio", "command": str(PYTHON_EXE), "args": [str(SERVER_PY)],
        "env": {"ZAEDRO_VAULT": str(Path(vault).resolve()), "ZAEDRO_BRAIN_READONLY": "1", "PYTHONUTF8": "1"},
    }}}


def build_cmd(prompt: str, *, model: str, budget_usd: float, mcp_config_path: Path) -> list[str]:
    return [
        "claude", "-p", "--model", model,
        "--strict-mcp-config", "--mcp-config", str(mcp_config_path), "--disable-slash-commands",
        "--output-format", "json", "--permission-mode", "dontAsk", "--permission-prompts", "none",
        "--tools", "", "--allowedTools", ",".join(f"mcp__brain__{t}" for t in READ_TOOLS),
        "--max-budget-usd", f"{budget_usd:.2f}", "--", prompt,
    ]


def parse_result(stdout: str, returncode: int, schema: dict[str, Any], budget_usd: float) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": False, "dados": None, "custo_usd": 0.0, "tokens": 0, "negacoes": 0, "motivos": []}
    if returncode != 0:
        out["motivos"].append(f"codigo_saida_{returncode}")
    try:
        res = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
    except (json.JSONDecodeError, IndexError):
        res = {}
        out["motivos"].append("saida_nao_json")
    out["custo_usd"] = float(res.get("total_cost_usd") or 0.0)
    usage = res.get("usage") or {}
    out["tokens"] = int(usage.get("input_tokens") or 0) + int(usage.get("output_tokens") or 0) + int(usage.get("cache_read_input_tokens") or 0)
    denials = res.get("permission_denials") or []
    out["negacoes"] = len(denials)
    if res.get("is_error"):
        out["motivos"].append(f"is_error:{res.get('subtype', '?')}")
    if denials:
        out["motivos"].append("negacoes_inesperadas")
    if out["custo_usd"] > budget_usd:
        out["motivos"].append("acima_do_orcamento")
    text = res.get("result") if isinstance(res.get("result"), str) else ""
    if "\ufffd" in text:
        out["motivos"].append("codificacao_corrompida")
    try:
        data = extract_json(text)
        errs = validate(data, schema)
        if errs:
            out["motivos"].append("schema:" + "; ".join(errs[:3]))
        else:
            out["dados"] = data
    except (ValueError, json.JSONDecodeError):
        out["motivos"].append("json_ausente")
    out["ok"] = out["dados"] is not None and not out["motivos"]
    return out


def call_claude(
    prompt: str,
    schema: dict[str, Any],
    *,
    vault: Path,
    state_dir: Path,
    model: str,
    budget_usd: float,
    timeout_s: int,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    cfg_path = Path(state_dir) / "mcp_brain_readonly.json"
    cfg_path.write_text(json.dumps(mcp_config(vault)), encoding="utf-8")
    full_prompt = (
        f"{prompt}\n\nResponda somente com um objeto JSON válido neste schema, sem texto antes ou depois:\n"
        f"{json.dumps(schema, ensure_ascii=False)}"
    )
    env = dict(os.environ)
    env["ZAEDRO_BRAIN_READONLY"] = "1"
    try:
        proc = runner(
            build_cmd(full_prompt, model=model, budget_usd=budget_usd, mcp_config_path=cfg_path),
            cwd=str(state_dir), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout_s, env=env,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "dados": None, "custo_usd": 0.0, "tokens": 0, "negacoes": 0, "motivos": ["timeout"]}
    except OSError as exc:
        print(f"claude indisponível: {exc}", file=sys.stderr)
        return {"ok": False, "dados": None, "custo_usd": 0.0, "tokens": 0, "negacoes": 0, "motivos": ["claude_indisponivel"]}
    return parse_result(proc.stdout or "", proc.returncode, schema, budget_usd)
