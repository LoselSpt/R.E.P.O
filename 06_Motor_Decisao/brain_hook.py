"""
Hook unificado de ciclo de vida do Zaedro Brain para Claude Code e Antigravity CLI (agy).

Uso:
  python brain_hook.py SessionStart --agent claude-code
  python brain_hook.py SessionStart --agent antigravity-cli

No SessionStart, emite um cartão factual de identidade e status do motor (< 10.000 caracteres)
no formato JSON esperado por cada ferramenta, convivendo com os hooks existentes do ai-memory
sem substituir nem duplicar conteúdo.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import gerar_adaptadores as ga  # noqa: E402
import zaedro_brain as zb  # noqa: E402
from vault_io import force_utf8_stdio, resolve_vault  # noqa: E402

MAX_CARD_CHARS = 9_500  # Margem segura abaixo do teto de 10.000 caracteres do Claude Code

BRAIN_TOOLS = (
    "avaliar_vaga",
    "registrar_decisao",
    "registrar_feedback",
    "buscar_notas",
    "montar_contexto",
    "ler_nota",
    "mapa_cofre",
    "status_motor",
)


def _normalize_event(raw: str) -> str:
    cleaned = raw.strip().lower().replace("_", "-")
    aliases = {
        "sessionstart": "session-start",
        "session-start": "session-start",
        "preinvocation": "pre-invocation",
        "pre-invocation": "pre-invocation",
        "userpromptsubmit": "user-prompt-submit",
        "user-prompt-submit": "user-prompt-submit",
        "pretooluse": "pre-tool-use",
        "pre-tool-use": "pre-tool-use",
        "posttooluse": "post-tool-use",
        "post-tool-use": "post-tool-use",
        "stop": "stop",
    }
    return aliases.get(cleaned, cleaned)


def detect_agent(stdin_payload: dict[str, Any], explicit_agent: str = "auto") -> str:
    if explicit_agent in ("claude-code", "antigravity-cli"):
        return explicit_agent
    # Antigravity usa camelCase estrito (protojson): conversationId, artifactDirectoryPath, workspacePaths
    if any(k in stdin_payload for k in ("conversationId", "artifactDirectoryPath", "workspacePaths", "hookEventName")):
        return "antigravity-cli"
    return "claude-code"


def build_identity_status_card(vault: Path) -> str:
    """Constrói um cartão factual e compacto (< 10.000 chars) de identidade e status do motor."""
    vault = Path(vault).resolve()
    nodes = zb.load_graph(vault)
    counts_by_type: dict[str, int] = {}
    pending_feedback = 0
    for n in nodes:
        t = n["type"]
        counts_by_type[t] = counts_by_type.get(t, 0) + 1
        if t == "feedback" and n.get("status") == "pendente_confirmacao":
            pending_feedback += 1

    st = zb.model_status(nodes)
    labeled = st["labeled"]
    min_ml = zb.MIN_LABELED_FOR_ML
    engine = st["engine"]

    try:
        persona = ga.load_persona(vault)
        persona_line = (
            f"v{persona['version']} (status={persona['status']}, trust={persona['trust']}, "
            f"sha256={persona['sha256'][:12]})"
        )
    except Exception as exc:  # pragma: no cover - fallback defensivo
        persona_line = f"indisponível ({exc})"

    counts_summary = ", ".join(f"{k}:{v}" for k, v in sorted(counts_by_type.items()))
    tools_list = ", ".join(BRAIN_TOOLS)

    lines = [
        "Zaedro Brain — Cartão de Identidade e Status (SessionStart)",
        f"- Identidade canônica: persona/core.md {persona_line}",
        f"- Cofre local (ZAEDRO_VAULT): {vault}",
        f"- Grafo do cofre: {len(nodes)} notas ({counts_summary})",
        f"- Motor decisório: engine={engine} | feedbacks trust:user={labeled}/{min_ml} | pendentes de confirmação={pending_feedback}",
        f"- Servidor MCP 'brain' (ferramentas): {tools_list} | prompt: persona",
        "- Separação de responsabilidades: memória episódica e handoffs pertencem ao ai-memory; "
        "identidade, regras, crenças curadas e vetos determinísticos pertencem ao Zaedro_Brain (MCP brain).",
        "- Política de vetos e treino: vetos determinísticos do motor (avaliar_vaga) são definitivos; "
        "feedbacks gravados via MCP ficam em pendente_confirmacao (trust: agent) até aprovação humana.",
    ]
    card = "\n".join(lines)
    if len(card) > MAX_CARD_CHARS:
        card = card[: MAX_CARD_CHARS - 20].rstrip() + "\n[truncado]"
    return card


def format_hook_output(event: str, agent: str, vault: Path) -> dict[str, Any]:
    norm_event = _normalize_event(event)
    if norm_event != "session-start":
        return {}

    card = build_identity_status_card(vault)
    if agent == "antigravity-cli":
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": card,
                    }
                }
            ]
        }
    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": card,
        }
    }


def _read_stdin_json(timeout_s: float = 0.1) -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    import threading

    buf: list[str] = []

    def _reader() -> None:
        try:
            buf.append(sys.stdin.read())
        except Exception:
            pass

    t = threading.Thread(target=_reader, daemon=True)
    t.start()
    t.join(timeout=timeout_s)
    if not buf:
        return {}
    raw = buf[0].strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Hook de ciclo de vida do Zaedro Brain (Claude Code e Antigravity CLI).")
    parser.add_argument("event", help="Evento de ciclo de vida (ex.: SessionStart, session-start)")
    parser.add_argument(
        "--agent",
        choices=["auto", "claude-code", "antigravity-cli"],
        default="auto",
        help="Harness de destino (padrão: auto, detecta via stdin JSON)",
    )
    parser.add_argument("--vault", default=None, help="Caminho do cofre Obsidian (ou env ZAEDRO_VAULT)")
    return parser


def main(argv: list[str] | None = None) -> int:
    force_utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        stdin_payload = _read_stdin_json() if args.agent == "auto" else {}
        agent = detect_agent(stdin_payload, args.agent)
        vault = resolve_vault(args.vault)
        payload = format_hook_output(args.event, agent, vault)
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception as exc:
        print(f"[brain-hook] aviso: falha ao montar contexto ({exc})", file=sys.stderr)
        sys.stdout.write("{}\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
