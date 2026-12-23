"""
Gerador de adaptadores de persona do Zaedro para Claude Code e Antigravity CLI (agy).

Princípios (Fase 4):
- Fonte única: <vault>/persona/core.md (< 200 linhas, < 24 KB, 6 seções XML).
- Trava de aprovação: recusa instalar fora do cofre se a persona não tiver status: aprovado e trust: user.
- Prévia segura: --dry-run --out <pasta> gera todos os adaptadores em uma pasta isolada.
- Verificação de deriva: --check valida persona_version + sha256 de cada adaptador e sai com código 1 em divergência.
- Sem symlinks (escreve cópias) e sem duplicação do núcleo por ferramenta:
  * Claude Code: núcleo de identidade em ~/.claude/CLAUDE.md (bloco marcado); tom/voz em ~/.claude/output-styles/zaedro.md.
  * Antigravity (agy): núcleo completo em ~/.gemini/config/AGENTS.md (bloco marcado); skill operacional em
    ~/.gemini/config/skills/zaedro/SKILL.md (nunca toca na skill kaedro).
- Preserva byte a byte tudo fora de <!-- zaedro:start --> ... <!-- zaedro:end --> e faz backup .bak-AAAAMMDD-HHMMSS.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from vault_io import atomic_write_bytes, parse_frontmatter, resolve_vault, validate_flat_frontmatter  # noqa: E402

MARKER_START = "<!-- zaedro:start -->"
MARKER_END = "<!-- zaedro:end -->"
META_RE = re.compile(
    r'^<!-- zaedro:meta persona_version="([^"]+)" persona_sha256="([0-9a-f]{64})" content_sha256="([0-9a-f]{64})" -->$',
    flags=re.M,
)

REQUIRED_SECTIONS = (
    "identity",
    "values",
    "hard_rules",
    "tone_and_verbosity",
    "self_identification",
    "examples",
)

MAX_PERSONA_LINES = 200
MAX_PERSONA_BYTES = 24_000


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_xml_section(text: str, tag: str) -> str | None:
    m = re.search(rf"<{tag}>(.*?)</{tag}>", text, flags=re.S)
    return m.group(1).strip() if m else None


def load_persona(vault: Path) -> dict[str, Any]:
    """Lê e valida <vault>/persona/core.md."""
    persona_path = Path(vault) / "persona" / "core.md"
    if not persona_path.is_file():
        raise FileNotFoundError(f"Persona canônica não encontrada: {persona_path}")

    raw_bytes = persona_path.read_bytes()
    text = raw_bytes.decode("utf-8")
    normalized = text.replace("\r\n", "\n")

    yaml_errors = validate_flat_frontmatter(normalized)
    if yaml_errors:
        raise ValueError(f"Frontmatter inválido em {persona_path}: {yaml_errors}")

    line_count = len(normalized.splitlines())
    if line_count >= MAX_PERSONA_LINES:
        raise ValueError(f"persona/core.md excede o limite de {MAX_PERSONA_LINES} linhas ({line_count} linhas).")
    if len(raw_bytes) >= MAX_PERSONA_BYTES:
        raise ValueError(f"persona/core.md excede o limite de {MAX_PERSONA_BYTES} bytes ({len(raw_bytes)} bytes).")

    sections: dict[str, str] = {}
    missing_sections: list[str] = []
    for tag in REQUIRED_SECTIONS:
        content = extract_xml_section(normalized, tag)
        if not content:
            missing_sections.append(tag)
        else:
            sections[tag] = content
    if missing_sections:
        raise ValueError(f"Seções XML obrigatórias ausentes em persona/core.md: {missing_sections}")

    meta = parse_frontmatter(normalized)
    status = str(meta.get("status", "")).strip()
    trust = str(meta.get("trust", "")).strip()
    version = str(meta.get("version", "0.1.0")).strip()

    return {
        "path": persona_path,
        "text": normalized,
        "meta": meta,
        "status": status,
        "trust": trust,
        "version": version,
        "sha256": sha256_text(normalized),
        "sections": sections,
        "approved": status == "aprovado" and trust == "user",
    }


def _strip_fill_comments(text: str) -> str:
    """Remove comentários de preenchimento (<!-- PREENCHER: ... -->) dos adaptadores renderizados."""
    cleaned = re.sub(r"\n?<!--\s*PREENCHER:.*?-->\n?", "\n", text, flags=re.S)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


def _format_xml(tag: str, content: str) -> str:
    return f"<{tag}>\n{_strip_fill_comments(content)}\n</{tag}>"


def _wrap_block(version: str, persona_sha: str, inner_body: str) -> str:
    body = inner_body.strip()
    content_sha = sha256_text(body)
    meta_line = (
        f'<!-- zaedro:meta persona_version="{version}" '
        f'persona_sha256="{persona_sha}" content_sha256="{content_sha}" -->'
    )
    return f"{MARKER_START}\n{meta_line}\n{body}\n{MARKER_END}"


def render_adapters(persona: dict[str, Any], vault: Path) -> list[dict[str, Any]]:
    """Renderiza os 4 adaptadores (sem duplicar núcleo por ferramenta, sem tocar em kaedro)."""
    sec = persona["sections"]
    ver = persona["version"]
    sha = persona["sha256"]
    vault_str = str(Path(vault).resolve())

    # 1. Claude Code — CLAUDE.md (núcleo de identidade + regras, sem duplicar tom/exemplos do output style)
    claude_core_inner = "\n\n".join([
        "## Zaedro — Núcleo de Identidade (gerado de Zaedro_Brain/persona/core.md)",
        f"Fonte canônica: `{vault_str}\\persona\\core.md` · versão `{ver}` · não editar este bloco à mão.",
        _format_xml("identity", sec["identity"]),
        _format_xml("values", sec["values"]),
        _format_xml("hard_rules", sec["hard_rules"]),
        _format_xml("self_identification", sec["self_identification"]),
    ])

    # 2. Claude Code — output-styles/zaedro.md (apenas tom, voz e exemplos)
    claude_style_frontmatter = (
        "---\n"
        "name: zaedro\n"
        "description: Tom direto, analítico e estruturado do Zaedro (gerado a partir de Zaedro_Brain/persona/core.md).\n"
        "keep-coding-instructions: true\n"
        "---\n\n"
    )
    claude_style_inner = "\n\n".join([
        "# Output Style — Zaedro (Tom e Voz)",
        f"Gerado de `{vault_str}\\persona\\core.md` (versão `{ver}`). Ativação no `settings.json` depende de aprovação do usuário.",
        _format_xml("tone_and_verbosity", sec["tone_and_verbosity"]),
        _format_xml("examples", sec["examples"]),
    ])

    # 3. Antigravity (agy) — ~/.gemini/config/AGENTS.md (único portador global do núcleo completo no agy)
    agy_agents_inner = "\n\n".join([
        "# Zaedro — Identidade Global (Antigravity CLI)",
        f"Fonte canônica: `{vault_str}\\persona\\core.md` · versão `{ver}` · não editar este bloco à mão.",
        _format_xml("identity", sec["identity"]),
        _format_xml("values", sec["values"]),
        _format_xml("hard_rules", sec["hard_rules"]),
        _format_xml("tone_and_verbosity", sec["tone_and_verbosity"]),
        _format_xml("self_identification", sec["self_identification"]),
        _format_xml("examples", sec["examples"]),
    ])

    # 4. Antigravity (agy) — ~/.gemini/config/skills/zaedro/SKILL.md (ponteiro operacional, sem duplicar o núcleo)
    agy_skill_frontmatter = (
        "---\n"
        "name: zaedro\n"
        "description: >-\n"
        "  Ativa o playbook operacional do Zaedro (catálogo de skills, motor decisório Zaedro_Brain\n"
        "  e limites de autonomia). A identidade canônica vive em Zaedro_Brain/persona/core.md.\n"
        "---\n\n"
    )
    agy_skill_inner = "\n\n".join([
        "# Zaedro — Playbook Operacional",
        f"A identidade, valores, regras e tom canônicos do Zaedro são mantidos em `{vault_str}\\persona\\core.md` "
        f"(versão `{ver}`) e carregados globalmente via `~/.gemini/config/AGENTS.md`.",
        "## Recursos Operacionais\n"
        f"- **Cofre e Motor Decisório:** `{vault_str}` (`06_Motor_Decisao/zaedro_brain.py`).\n"
        "- **Catálogo de Skills:** consultar sob demanda via `python <WORKSPACE_DIR>\\Programas\\ailab.py skills search \"<termo>\"` e ler apenas o `SKILL.md` necessário.\n"
        "- **Limites de Autonomia:** em rotinas agendadas, leitura e escrita apenas no cofre e na memória; ações externas ou irreversíveis entram em `Inbox/` para aprovação de João Vitor.\n"
        "- **Irmão Kaedro:** assuntos de Godot 4.x / Game Dev pertencem à skill `kaedro` (mantida separada).",
    ])

    return [
        {
            "id": "claude_md",
            "rel_path": Path(".claude") / "CLAUDE.md",
            "mode": "merge_block",
            "prefix": "",
            "block": _wrap_block(ver, sha, claude_core_inner),
        },
        {
            "id": "claude_output_style",
            "rel_path": Path(".claude") / "output-styles" / "zaedro.md",
            "mode": "managed_file",
            "prefix": claude_style_frontmatter,
            "block": _wrap_block(ver, sha, claude_style_inner),
        },
        {
            "id": "agy_global_agents",
            "rel_path": Path(".gemini") / "config" / "AGENTS.md",
            "mode": "merge_block",
            "prefix": "",
            "block": _wrap_block(ver, sha, agy_agents_inner),
        },
        {
            "id": "agy_zaedro_skill",
            "rel_path": Path(".gemini") / "config" / "skills" / "zaedro" / "SKILL.md",
            "mode": "managed_file",
            "prefix": agy_skill_frontmatter,
            "block": _wrap_block(ver, sha, agy_skill_inner),
        },
    ]


def merge_marked_block(existing_bytes: bytes | None, block_lf: str, prefix_lf: str = "", mode: str = "merge_block") -> bytes:
    """Mescla o bloco marcado preservando byte a byte tudo fora de <!-- zaedro:start --> ... <!-- zaedro:end -->."""
    if mode == "managed_file":
        nl_s = "\r\n" if (existing_bytes and b"\r\n" in existing_bytes) else "\n"
        return (prefix_lf + block_lf + "\n").replace("\n", nl_s).encode("utf-8")

    if existing_bytes is None:
        return (block_lf + "\n").encode("utf-8")

    nl = b"\r\n" if b"\r\n" in existing_bytes else b"\n"
    start_b = MARKER_START.encode("utf-8")
    end_b = MARKER_END.encode("utf-8")
    block_b = block_lf.replace("\n", "\r\n" if nl == b"\r\n" else "\n").encode("utf-8")

    s_idx = existing_bytes.find(start_b)
    e_idx = existing_bytes.find(end_b, s_idx + len(start_b)) if s_idx != -1 else -1

    if s_idx != -1 and e_idx != -1:
        before = existing_bytes[:s_idx]
        after = existing_bytes[e_idx + len(end_b):]
        return before + block_b + after

    # Arquivo existente sem bloco: preserva tudo byte a byte e anexa o bloco ao final
    if not existing_bytes:
        return block_b + nl
    if existing_bytes.endswith((b"\r\n\r\n", b"\n\n")):
        sep = b""
    elif existing_bytes.endswith((b"\r\n", b"\n")):
        sep = nl
    else:
        sep = nl + nl
    return existing_bytes + sep + block_b + nl


def _backup_file(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak-{stamp}")
    counter = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.bak-{stamp}-{counter}")
        counter += 1
    shutil.copy2(path, backup)
    return backup


def apply_adapters(
    vault: Path,
    *,
    dry_run: bool = False,
    out_dir: Path | None = None,
    home_dir: Path | None = None,
) -> dict[str, Any]:
    """Gera (ou pré-visualiza) os adaptadores. Recusa instalar fora do cofre sem aprovação."""
    vault = Path(vault)
    persona = load_persona(vault)

    if not dry_run and not persona["approved"]:
        raise PermissionError(
            "Recusado instalar fora do cofre: persona/core.md ainda não está aprovada "
            f"(status={persona['status']!r}, trust={persona['trust']!r}). "
            "Altere para status: aprovado e trust: user após revisar a persona, ou use --dry-run."
        )

    base_dir = Path(out_dir) if dry_run else Path(home_dir or Path.home())
    if dry_run and out_dir is None:
        base_dir = vault.parent / "Programas" / "Zaedro_Adaptadores_Preview"

    adapters = render_adapters(persona, vault)
    results: list[dict[str, Any]] = []

    for ad in adapters:
        target = base_dir / ad["rel_path"]
        target_bytes = target.read_bytes() if target.exists() else None
        base_bytes = target_bytes
        # Em dry-run, se o arquivo real existe em home_dir e ainda não existe no preview,
        # copiamos a base real para a prévia de merge_block para demonstrar preservação real.
        if dry_run and base_bytes is None and ad["mode"] == "merge_block":
            real_home = Path(home_dir or Path.home())
            real_src = real_home / ad["rel_path"]
            if real_src.is_file():
                base_bytes = real_src.read_bytes()

        new_bytes = merge_marked_block(base_bytes, ad["block"], prefix_lf=ad["prefix"], mode=ad["mode"])
        changed = (target_bytes != new_bytes)
        backup_path: Path | None = None

        if changed:
            if not dry_run and target.exists():
                backup_path = _backup_file(target)
            atomic_write_bytes(target, new_bytes)

        results.append({
            "id": ad["id"],
            "path": target,
            "changed": changed,
            "backup": backup_path,
        })

    return {
        "persona_version": persona["version"],
        "persona_sha256": persona["sha256"],
        "approved": persona["approved"],
        "dry_run": dry_run,
        "base_dir": base_dir,
        "adapters": results,
    }


def check_adapters(vault: Path, *, root_dir: Path | None = None) -> dict[str, Any]:
    """Verifica se todos os adaptadores existem, batem persona_version + sha256 e não foram editados à mão."""
    vault = Path(vault)
    persona = load_persona(vault)
    base_dir = Path(root_dir or Path.home())
    adapters = render_adapters(persona, vault)

    issues: list[dict[str, str]] = []
    checked: list[str] = []

    for ad in adapters:
        target = base_dir / ad["rel_path"]
        if not target.is_file():
            issues.append({"id": ad["id"], "path": str(target), "reason": "arquivo ausente"})
            continue

        raw = target.read_text(encoding="utf-8").replace("\r\n", "\n")
        if raw.count(MARKER_START) != 1 or raw.count(MARKER_END) != 1:
            issues.append({"id": ad["id"], "path": str(target), "reason": "marcadores zaedro ausentes ou duplicados"})
            continue
        s_idx = raw.find(MARKER_START)
        e_idx = raw.find(MARKER_END, s_idx + len(MARKER_START))
        if e_idx == -1:
            issues.append({"id": ad["id"], "path": str(target), "reason": "marcadores zaedro mal ordenados"})
            continue

        block = raw[s_idx:e_idx + len(MARKER_END)]
        m = META_RE.search(block)
        if not m:
            issues.append({"id": ad["id"], "path": str(target), "reason": "carimbo zaedro:meta ausente ou inválido"})
            continue

        found_ver, found_psha, found_csha = m.group(1), m.group(2), m.group(3)
        # Extrai o corpo real após a linha zaedro:meta até antes de <!-- zaedro:end -->
        after_meta = block[m.end():]
        inner = after_meta[:after_meta.rfind(MARKER_END)].strip()
        actual_csha = sha256_text(inner)

        if actual_csha != found_csha:
            issues.append({
                "id": ad["id"],
                "path": str(target),
                "reason": "conteúdo editado à mão (content_sha256 diverge do carimbo)",
            })
            continue
        if found_ver != persona["version"] or found_psha != persona["sha256"]:
            issues.append({
                "id": ad["id"],
                "path": str(target),
                "reason": (
                    f"desatualizado em relação à persona "
                    f"(adaptador v={found_ver}, atual v={persona['version']})"
                ),
            })
            continue
        if block != ad["block"]:
            issues.append({
                "id": ad["id"],
                "path": str(target),
                "reason": "bloco gerado diverge do render atual",
            })
            continue
        if ad["mode"] == "managed_file" and raw != ad["prefix"] + ad["block"] + "\n":
            issues.append({
                "id": ad["id"],
                "path": str(target),
                "reason": "frontmatter ou conteúdo fora do bloco editado à mão em arquivo gerenciado",
            })
            continue

        checked.append(ad["id"])

    return {
        "ok": len(issues) == 0,
        "checked": checked,
        "issues": issues,
        "persona_version": persona["version"],
        "persona_sha256": persona["sha256"],
        "root_dir": base_dir,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gera e valida adaptadores de persona do Zaedro para Claude Code e Antigravity CLI (agy)."
    )
    parser.add_argument("--vault", default=None, help="Caminho do cofre Obsidian (ou env ZAEDRO_VAULT)")
    parser.add_argument("--dry-run", action="store_true", help="Gera prévia em --out sem tocar em arquivos reais")
    parser.add_argument("--out", default=None, help="Pasta de saída para --dry-run")
    parser.add_argument("--check", action="store_true", help="Verifica carimbo persona_version + sha256 (sai com 1 se divergir)")
    parser.add_argument("--home", default=None, help="Diretório home alternativo (uso em testes/validação)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    vault = resolve_vault(args.vault)
    home = Path(args.home) if args.home else None

    if args.check:
        root = Path(args.out) if args.out else home
        res = check_adapters(vault, root_dir=root)
        if res["ok"]:
            print(
                f"OK: {len(res['checked'])} adaptadores íntegros "
                f"(persona v{res['persona_version']}, sha256={res['persona_sha256'][:12]}) em {res['root_dir']}"
            )
            return 0
        print("DIVERGÊNCIA DETECTADA nos adaptadores:", file=sys.stderr)
        for iss in res["issues"]:
            print(f"  - [{iss['id']}] {iss['path']}: {iss['reason']}", file=sys.stderr)
        return 1

    try:
        res = apply_adapters(
            vault,
            dry_run=bool(args.dry_run),
            out_dir=Path(args.out) if args.out else None,
            home_dir=home,
        )
    except (PermissionError, FileNotFoundError, ValueError) as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1

    mode_label = "PRÉVIA (--dry-run)" if res["dry_run"] else "INSTALAÇÃO"
    status_note = "aprovada" if res["approved"] else "rascunho (apenas prévia)"
    print(f"OK [{mode_label}]: persona v{res['persona_version']} ({status_note}) em {res['base_dir']}")
    for ad in res["adapters"]:
        state = "gravado" if ad["changed"] else "sem alterações"
        bak = f" (backup: {ad['backup'].name})" if ad["backup"] else ""
        print(f"  - [{ad['id']}] {ad['path']} [{state}]{bak}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
