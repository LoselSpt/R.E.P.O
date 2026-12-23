"""
Camada de I/O segura do cofre Zaedro Brain (compartilhada por zaedro_brain, build_canvas e seed_vault).

- Escrita atômica (arquivo temporário no mesmo diretório + os.replace), preservando CRLF vs LF.
- Parser/atualizador de frontmatter YAML plano (Obsidian Properties).
- Validador de YAML plano: chaves planas, listas simples, "[[links]]" sempre entre aspas,
  números literais para weight/confidence/propensity/score.
- Typed Links (supports::, inhibits::, evidence_for::, causes::, recalibrates::) no formato de
  inline fields do Dataview (também lidos pelo Breadcrumbs).
"""
from __future__ import annotations

import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from typing import Iterable

FRONTMATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|$)", flags=re.S)

ZAEDRO_VAULT_ENV = "ZAEDRO_VAULT"
DEFAULT_VAULT = Path(__file__).resolve().parent.parent


def resolve_vault(cli_vault: str | Path | None = None) -> Path:
    """Resolve o caminho do cofre: --vault > variável ZAEDRO_VAULT > pasta pai de 06_Motor_Decisao."""
    if cli_vault is not None and str(cli_vault).strip():
        return Path(cli_vault)
    env_val = os.environ.get(ZAEDRO_VAULT_ENV, "").strip()
    if env_val:
        return Path(env_val)
    return DEFAULT_VAULT

# Chaves que DEVEM ser números literais (sem aspas) no frontmatter.
NUMERIC_KEYS = frozenset({"weight", "confidence", "propensity", "score", "sampled_score", "heuristic_score", "label"})

TRUST_LEVELS = ("user", "verified", "agent", "external")
PHASE4_FRONTMATTER_FIELDS = (
    "trust",
    "source",
    "valid_from",
    "valid_to",
    "recorded_at",
    "superseded_by",
    "derived",
    "last_accessed",
)

TOP_KEY_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):(?:\s+(.*))?$")
LIST_ITEM_RE = re.compile(r"^\s+-\s+(.*)$")
NUMBER_RE = re.compile(r"^-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$")


# =============================================================================
# Escrita atômica
# =============================================================================

def _detect_newline(path: Path, text: str) -> str:
    """Preserva o estilo de quebra de linha do arquivo existente; senão, o estilo do texto novo."""
    if path.exists():
        try:
            head = path.read_bytes()
        except OSError:
            head = b""
        if head:
            return "\r\n" if b"\r\n" in head else "\n"
    return "\r\n" if "\r\n" in text else "\n"


def atomic_write_bytes(path: Path | str, data: bytes) -> Path:
    """Grava `data` em `path` de forma atômica (tmp no mesmo diretório + os.replace)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        # No Windows, os.replace pode falhar momentaneamente se outro processo (ex.: indexador) segurar o arquivo.
        for attempt in range(5):
            try:
                os.replace(tmp_name, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return path


def atomic_write_text(path: Path | str, text: str, newline: str | None = None, encoding: str = "utf-8") -> Path:
    """Grava `text` em `path` de forma atômica (tmp no mesmo diretório + os.replace).

    `newline=None` preserva CRLF/LF do arquivo existente. A escrita usa bytes explícitos para que o
    Windows não traduza "\\n" em "\\r\\n" por conta própria.
    """
    path = Path(path)
    nl = newline or _detect_newline(path, text)
    normalized = text.replace("\r\n", "\n")
    if nl == "\r\n":
        normalized = normalized.replace("\n", "\r\n")
    return atomic_write_bytes(path, normalized.encode(encoding))


# =============================================================================
# Frontmatter YAML plano
# =============================================================================

def _unquote(v: str) -> str:
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return v.strip('"').strip("'")


def parse_frontmatter(text: str) -> dict:
    m = FRONTMATTER_RE.match(text)
    if not m:
        return {}
    meta: dict = {}
    cur_key = None
    for line in m.group(1).splitlines():
        if line.lstrip().startswith("#"):
            continue
        if re.match(r"^\s*-\s+", line) and cur_key:
            meta.setdefault(cur_key, [])
            if isinstance(meta[cur_key], list):
                meta[cur_key].append(_unquote(line.split("-", 1)[1]))
            continue
        if ":" in line:
            k, v = line.split(":", 1)
            k = k.strip()
            v = _unquote(v)
            cur_key = k
            if v == "":
                meta[k] = []
            else:
                try:
                    num = float(v)
                    meta[k] = num if math.isfinite(num) else v
                except ValueError:
                    meta[k] = v
    return meta


def update_frontmatter_fields(text: str, updates: dict) -> str:
    """Atualiza chaves escalares no frontmatter YAML preservando tags, ordem, quebras de linha e corpo Markdown."""
    sep = "\r\n" if "\r\n" in text else "\n"
    m = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*(\r?\n|$)", text, flags=re.S)
    if not m:
        header_lines = ["---"] + [f"{k}: {yaml_scalar(v)}" for k, v in updates.items()] + ["---", ""]
        return sep.join(header_lines) + text

    fm_lines = m.group(1).splitlines()
    body = text[m.end():]
    remaining = dict(updates)
    new_lines = []

    for line in fm_lines:
        if not line.lstrip().startswith("#") and not re.match(r"^\s*-\s+", line) and ":" in line:
            key = line.split(":", 1)[0].strip()
            if key in remaining:
                new_lines.append(f"{key}: {yaml_scalar(remaining.pop(key))}")
                continue
        new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f"{key}: {yaml_scalar(val)}")

    return f"---{sep}" + sep.join(new_lines) + f"{sep}---{sep}" + body


def yaml_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def yaml_scalar(v) -> str:
    """Serializa um valor escalar como YAML plano compatível com Obsidian Properties."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError(f"Valor numérico não finito no YAML: {v}")
        return repr(round(v, 6))
    s = str(v)
    if s == "" or "[[" in s or re.search(r"[:#\[\]{}&*!|>'\"%@`,]", s) or s.strip() != s:
        return yaml_quote(s)
    return s


def frontmatter_lines(fields: dict, lists: dict | None = None) -> list[str]:
    """Gera as linhas de um frontmatter plano: escalares primeiro, depois listas (block style)."""
    out = ["---"]
    for k, v in fields.items():
        out.append(f"{k}: {yaml_scalar(v)}")
    for k, items in (lists or {}).items():
        out.append(f"{k}:")
        for it in items:
            out.append(f"  - {yaml_scalar(it)}")
    out.append("---")
    return out


def validate_flat_frontmatter(text: str) -> list[str]:
    """Retorna a lista de violações do padrão Obsidian Properties (vazia = válido)."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        return ["Frontmatter YAML ausente"]
    errors: list[str] = []
    list_key: str | None = None
    seen: set[str] = set()
    for i, line in enumerate(m.group(1).splitlines(), start=2):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        item = LIST_ITEM_RE.match(line)
        if item:
            if list_key is None:
                errors.append(f"L{i}: item de lista sem chave de lista: {line!r}")
                continue
            val = item.group(1).strip()
            if re.match(r"^[A-Za-z_][\w-]*:\s", val + " ") and not val.startswith('"'):
                errors.append(f"L{i}: lista de objetos (YAML aninhado) em '{list_key}': {line!r}")
            if "[[" in val and not (val.startswith('"') and val.endswith('"')):
                errors.append(f"L{i}: wikilink sem aspas em lista '{list_key}': {line!r}")
            continue
        top = TOP_KEY_RE.match(line)
        if not top:
            if line[:1].isspace():
                errors.append(f"L{i}: YAML aninhado (chave indentada) não é permitido: {line!r}")
            else:
                errors.append(f"L{i}: linha inválida no frontmatter: {line!r}")
            list_key = None
            continue
        key, raw = top.group(1), (top.group(2) or "").strip()
        if key in seen:
            errors.append(f"L{i}: chave duplicada '{key}'")
        seen.add(key)
        if raw == "":
            list_key = key
            continue
        list_key = None
        if "[[" in raw and not (raw.startswith('"') and raw.endswith('"')):
            errors.append(f"L{i}: wikilink no YAML precisa de aspas (\"[[Nota]]\"): {line!r}")
        elif raw.startswith("{"):
            errors.append(f"L{i}: mapa inline (YAML aninhado) em '{key}'")
        elif raw.startswith("[") and not raw.startswith("[["):
            errors.append(f"L{i}: lista inline em '{key}' (use lista em bloco '  - item')")
        if key in NUMERIC_KEYS and not NUMBER_RE.match(raw):
            errors.append(f"L{i}: '{key}' deve ser número literal sem aspas (ex.: {key}: 0.85), recebido {raw!r}")
    return errors


def write_note(path: Path | str, text: str) -> Path:
    """Valida o frontmatter plano e grava a nota Markdown atomicamente."""
    errors = validate_flat_frontmatter(text)
    if errors:
        raise ValueError(f"Frontmatter fora do padrão Obsidian Properties em {Path(path).name}: {errors}")
    return atomic_write_text(path, text)


def ensure_phase4_frontmatter(text: str, default_source: str = "vault", today: str | None = None) -> str:
    """Adiciona (idempotente) os campos de governança/temporalidade ausentes no frontmatter YAML plano.

    Não sobrescreve valores já preenchidos (ex.: trust: agent na persona ou trust: user em feedbacks).
    Padrões para notas existentes:
      - trust: verified (inclusive feedbacks existentes até confirmação do usuário)
      - valid_from / recorded_at / last_accessed: igual a updated (ou today)
      - valid_to / superseded_by: ""
      - derived: true para notas de comunidade (e hub), false para as demais
    """
    m = FRONTMATTER_RE.match(text)
    if not m:
        return text
    meta = parse_frontmatter(text)
    from datetime import date as _date

    fallback_date = today or _date.today().isoformat()
    updated = str(meta.get("updated") or fallback_date)
    note_type = str(meta.get("type", ""))
    is_derived = note_type in ("comunidade", "hub")

    defaults = {
        "trust": "verified",
        "source": "derived_sync" if is_derived else default_source,
        "valid_from": updated,
        "valid_to": "",
        "recorded_at": updated,
        "superseded_by": "",
        "derived": is_derived,
        "last_accessed": updated,
    }
    updates = {k: v for k, v in defaults.items() if k not in meta}
    if not updates:
        return text
    return update_frontmatter_fields(text, updates)


# =============================================================================
# Typed Links (Dataview inline fields / Breadcrumbs)
# =============================================================================

TYPED_LINKS_HEADER = "## Relações Tipadas"
TYPED_LINKS_MARKER = "%% zaedro:typed-links — gerado automaticamente a partir das listas acima; não editar à mão %%"
TYPED_RELATIONS = ("supports", "inhibits", "evidence_for", "causes", "recalibrates")


def relation_for(src_type: str, dst_type: str) -> str | None:
    """Regra determinística (origem, destino) -> tipo de aresta. None = sem aresta tipada."""
    if dst_type in ("hub", "plano", "comunidade", "simulacao"):
        return None
    if src_type in ("evidencia", "projeto"):
        return "evidence_for"
    if src_type == "aprendizado":
        return "supports"
    if src_type == "restricao":
        return "causes" if dst_type == "decisao" else "inhibits"
    if src_type == "feedback":
        return None if dst_type == "dominio" else "recalibrates"
    if src_type == "skill":
        if dst_type == "decisao":
            return "causes"
        if dst_type in ("dominio", "skill"):
            return "supports"
        return None
    if src_type == "decisao":
        return "supports" if dst_type == "dominio" else None
    return None


def strip_typed_links_section(text: str) -> str:
    """Remove a seção gerada de Relações Tipadas (idempotência)."""
    pattern = re.compile(
        r"(?:\r?\n)*^" + re.escape(TYPED_LINKS_HEADER) + r"[ \t]*\r?\n.*?(?=^## |\Z)",
        flags=re.S | re.M,
    )
    return pattern.sub("", text).rstrip() + ("\r\n" if "\r\n" in text else "\n")


def body_links(text: str) -> list[str]:
    """Wikilinks do corpo (fora do frontmatter e da seção tipada), em ordem e sem duplicatas."""
    m = FRONTMATTER_RE.match(text)
    body = text[m.end():] if m else text
    body = strip_typed_links_section(body)
    out: list[str] = []
    for t in re.findall(r"\[\[([^\]|#\\]+)", body):
        t = t.strip()
        if t and t not in out:
            out.append(t)
    return out


def typed_relations(src_type: str, links: Iterable[str], type_by_stem: dict[str, str]) -> list[tuple[str, str]]:
    rels: list[tuple[str, str]] = []
    for target in links:
        rel = relation_for(src_type, type_by_stem.get(target, ""))
        if rel and (rel, target) not in rels:
            rels.append((rel, target))
    return rels


def render_typed_links(rels: list[tuple[str, str]]) -> str:
    if not rels:
        return ""
    lines = [TYPED_LINKS_HEADER, TYPED_LINKS_MARKER]
    lines += [f"- {rel}:: [[{target}]]" for rel, target in rels]
    return "\n".join(lines)


def apply_typed_links(text: str, type_by_stem: dict[str, str]) -> str:
    """Recalcula (idempotente) a seção de Relações Tipadas de uma nota a partir de seus wikilinks."""
    src_type = str(parse_frontmatter(text).get("type", ""))
    rels = typed_relations(src_type, body_links(text), type_by_stem)
    base = strip_typed_links_section(text)
    section = render_typed_links(rels)
    if not section:
        return base
    nl = "\r\n" if "\r\n" in text else "\n"
    return base.rstrip() + nl + nl + section.replace("\n", nl) + nl


# Pastas operacionais das rotinas (Fase 8): relatórios de execução e caixa de revisão. São escritas por rotinas
# (`trust: agent`) e ficam fora do grafo, do índice e do Canvas, para não virarem neurônios nem evidência.
OPERATIONAL_DIRS = ("Runs", "Inbox")
IGNORED_ROOT_FILES = frozenset({"README.md", "CONTRIBUTING.md", "CHANGELOG.md"})


def iter_markdown(root: Path, *, include_operational: bool = False) -> list[Path]:
    """Notas .md do cofre fora de pastas ocultas, em ordem (mesmo conjunto e ordem de `sorted(rglob)` + `is_hidden`).

    Por padrão também pula as pastas operacionais de primeiro nível (`Runs/`, `Inbox/`) e arquivos
    de documentação do repositório na raiz (`README.md`, `CONTRIBUTING.md`, `CHANGELOG.md`).

    Poda as pastas ocultas durante a varredura: `rglob` entrava no `.venv` (~12 mil arquivos) a cada busca e
    custava ~0,5 s por chamada da assinatura do índice (Fase 7).
    """
    root = Path(root)
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        at_root = Path(dirpath) == root
        dirnames[:] = [
            d for d in dirnames
            if not d.startswith(".") and (include_operational or not (at_root and d in OPERATIONAL_DIRS))
        ]
        for name in filenames:
            if name.endswith(".md") and not name.startswith(".") and not (at_root and name in IGNORED_ROOT_FILES):
                found.append(Path(dirpath) / name)
    return sorted(found)


def is_hidden(path: Path, root: Path) -> bool:
    """True se algum segmento relativo ao cofre começar com '.' (.obsidian, .pytest_cache, .tmp_...)."""
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        parts = path.parts
    return any(p.startswith(".") for p in parts)


def force_utf8_stdio() -> None:
    """Força UTF-8 em stdout/stderr, independente da página de código do console.

    No Windows o Python usa a página de código do console (cp1252) quando stdout é um pipe e
    `PYTHONUTF8` não está definido. Hooks e CLIs que imprimem JSON com acentos para outro processo
    (Claude Code, agy) precisam de UTF-8, senão o leitor recebe bytes inválidos ("Cart�o").
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8")
        except (ValueError, OSError):
            pass
