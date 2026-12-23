"""
Wrapper das rotinas autônomas do Zaedro (Fase 8, seção 4.5 do relatório).

Cada execução passa por:
1. kill switch nível 1: arquivo `STOP` na raiz do cofre, checado antes da execução e antes de cada ação;
2. trava de instância única por rotina (msvcrt/fcntl, sem processo zumbi segurando arquivo);
3. orçamento diário em US$ para rotinas de linguagem (estimativa do próprio `claude -p`);
4. lista de ações permitidas por rotina; qualquer outra levanta `AcaoNaoPermitida`;
5. idempotência: id por execução e hash estável por item, guardados em SQLite;
6. rastro: uma linha JSONL por execução e uma nota `Runs/AAAA-MM-DD-rotina.md` montada só pelo Python;
7. commit git local apenas dos caminhos que a rotina pode alterar; `persona/` e o código nunca entram.

O estado fica em `<cofre>/.zaedro_rotinas/` (oculto: fora do índice, do grafo e do git).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import traceback
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
if str(MOTOR_DIR) not in sys.path:
    sys.path.insert(0, str(MOTOR_DIR))

from vault_io import atomic_write_text  # noqa: E402

CONFIG_PATH = HERE / "config.json"
STATE_DIRNAME = ".zaedro_rotinas"
STOP_FILENAME = "STOP"
KNOWN_ACTIONS = frozenset({"regenerar_derivados", "escrever_runs", "escrever_inbox", "notificar", "commit"})
# Caminhos que cada ação autoriza a alterar (prefixo relativo ao cofre, com "/")
ACTION_PATHS: dict[str, tuple[str, ...]] = {
    "escrever_runs": ("Runs/",),
    "escrever_inbox": ("Inbox/",),
    "regenerar_derivados": ("00_Dashboard_Zaedro.md", "00_Mapa_Neural_Zaedro.canvas", "11_Comunidades/"),
}
# Nunca alterados por rotina, mesmo que alguma ação pareça autorizar
PROTECTED_PREFIXES = ("persona/", "06_Motor_Decisao/", ".git/")


class Parado(Exception):
    """Kill switch acionado (arquivo STOP)."""


class AcaoNaoPermitida(Exception):
    """A rotina tentou uma ação fora da sua lista."""


# =============================================================================
# Configuração
# =============================================================================

def load_config(path: Path = CONFIG_PATH) -> dict[str, Any]:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    for name, r in cfg["rotinas"].items():
        if r.get("tipo") not in ("deterministica", "llm"):
            raise ValueError(f"rotina {name}: tipo inválido")
        unknown = set(r.get("acoes", [])) - KNOWN_ACTIONS
        if unknown:
            raise ValueError(f"rotina {name}: ações desconhecidas {sorted(unknown)}")
        if r["tipo"] == "llm" and float(r.get("orcamento_usd", 0)) <= 0:
            raise ValueError(f"rotina {name}: rotina de linguagem exige orcamento_usd > 0")
    return cfg


def stable_hash(*parts: Any) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def state_dir(vault: Path) -> Path:
    d = Path(vault) / STATE_DIRNAME
    (d / "locks").mkdir(parents=True, exist_ok=True)
    (d / "logs").mkdir(parents=True, exist_ok=True)
    return d


def stop_requested(vault: Path) -> bool:
    return (Path(vault) / STOP_FILENAME).exists()


# =============================================================================
# Estado em SQLite (execuções, itens processados, notificações, chave-valor)
# =============================================================================

class Estado:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY, rotina TEXT NOT NULL, inicio TEXT NOT NULL, fim TEXT,
                status TEXT NOT NULL, custo_usd REAL NOT NULL DEFAULT 0, resumo TEXT NOT NULL DEFAULT '{}'
            );
            CREATE INDEX IF NOT EXISTS idx_runs_rotina ON runs(rotina, inicio);
            CREATE TABLE IF NOT EXISTS processados (
                rotina TEXT NOT NULL, item_hash TEXT NOT NULL, run_id TEXT NOT NULL, ts TEXT NOT NULL,
                PRIMARY KEY (rotina, item_hash)
            );
            CREATE TABLE IF NOT EXISTS notificacoes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, item_hash TEXT NOT NULL UNIQUE, run_id TEXT NOT NULL,
                rotina TEXT NOT NULL, nivel TEXT NOT NULL, codigo TEXT NOT NULL, texto TEXT NOT NULL,
                criada TEXT NOT NULL, enviada TEXT
            );
            CREATE TABLE IF NOT EXISTS kv (chave TEXT PRIMARY KEY, valor TEXT NOT NULL);
            """
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # --- execuções ---
    def start_run(self, run_id: str, rotina: str, inicio: datetime) -> None:
        self.conn.execute("INSERT INTO runs(run_id, rotina, inicio, status) VALUES (?, ?, ?, 'rodando')", (run_id, rotina, inicio.isoformat()))
        self.conn.commit()

    def finish_run(self, run_id: str, fim: datetime, status: str, custo: float, resumo: dict[str, Any]) -> None:
        self.conn.execute(
            "UPDATE runs SET fim = ?, status = ?, custo_usd = ?, resumo = ? WHERE run_id = ?",
            (fim.isoformat(), status, float(custo), json.dumps(resumo, ensure_ascii=False), run_id),
        )
        self.conn.commit()

    def spent_on(self, day: str) -> float:
        row = self.conn.execute("SELECT COALESCE(SUM(custo_usd), 0) FROM runs WHERE substr(inicio, 1, 10) = ?", (day,)).fetchone()
        return float(row[0])

    def last_success(self, rotina: str) -> datetime | None:
        row = self.conn.execute(
            "SELECT MAX(fim) FROM runs WHERE rotina = ? AND status IN ('ok', 'ok_com_alertas')", (rotina,)
        ).fetchone()
        return datetime.fromisoformat(row[0]) if row and row[0] else None

    def runs_since(self, since: datetime) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM runs WHERE inicio >= ? ORDER BY inicio", (since.isoformat(),)).fetchall()

    # --- idempotência ---
    def processed(self, rotina: str, item_hash: str) -> bool:
        return self.conn.execute("SELECT 1 FROM processados WHERE rotina = ? AND item_hash = ?", (rotina, item_hash)).fetchone() is not None

    def mark_processed(self, rotina: str, item_hash: str, run_id: str) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO processados(rotina, item_hash, run_id, ts) VALUES (?, ?, ?, ?)",
            (rotina, item_hash, run_id, datetime.now().isoformat()),
        )
        self.conn.commit()
        return cur.rowcount == 1

    # --- notificações ---
    def queue_notification(self, item_hash: str, run_id: str, rotina: str, nivel: str, codigo: str, texto: str) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO notificacoes(item_hash, run_id, rotina, nivel, codigo, texto, criada) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (item_hash, run_id, rotina, nivel, codigo, texto, datetime.now().isoformat()),
        )
        self.conn.commit()
        return cur.rowcount == 1

    def pending_notifications(self, nivel: str | None = None) -> list[sqlite3.Row]:
        if nivel:
            return self.conn.execute("SELECT * FROM notificacoes WHERE enviada IS NULL AND nivel = ? ORDER BY id", (nivel,)).fetchall()
        return self.conn.execute("SELECT * FROM notificacoes WHERE enviada IS NULL ORDER BY id").fetchall()

    def mark_sent(self, ids: list[int]) -> None:
        now = datetime.now().isoformat()
        self.conn.executemany("UPDATE notificacoes SET enviada = ? WHERE id = ?", [(now, i) for i in ids])
        self.conn.commit()

    # --- chave-valor ---
    def get(self, chave: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT valor FROM kv WHERE chave = ?", (chave,)).fetchone()
        return row[0] if row else default

    def set(self, chave: str, valor: str) -> None:
        self.conn.execute("INSERT INTO kv(chave, valor) VALUES (?, ?) ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor", (chave, valor))
        self.conn.commit()


# =============================================================================
# Trava de instância única
# =============================================================================

@contextlib.contextmanager
def instance_lock(path: Path) -> Iterator[bool]:
    """Rende True com a trava obtida, False se outra instância já está rodando. O SO solta a trava se o processo morrer."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "a+b")
    acquired = False
    try:
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except OSError:
            acquired = False
        yield acquired
    finally:
        if acquired:
            try:
                if os.name == "nt":
                    import msvcrt
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


# =============================================================================
# Snapshot do cofre (para saber o que a rotina alterou)
# =============================================================================

def snapshot(vault: Path) -> dict[str, str]:
    vault = Path(vault)
    out: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(vault):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if name.startswith("."):
                continue
            p = Path(dirpath) / name
            rel = str(p.relative_to(vault)).replace("\\", "/")
            if rel.startswith("06_Motor_Decisao/") and not rel.endswith(".md"):
                continue  # código e venv: fora do escopo do diff (o .venv já é oculto)
            try:
                out[rel] = hashlib.sha1(p.read_bytes()).hexdigest()
            except OSError:
                continue
    return out


def diff_snapshots(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))


def allowed_paths_for(actions: list[str]) -> tuple[str, ...]:
    prefixes: list[str] = []
    for a in actions:
        prefixes.extend(ACTION_PATHS.get(a, ()))
    return tuple(prefixes)


def classify_changes(changed: list[str], actions: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Separa (permitidos, fora_do_escopo, protegidos)."""
    allowed = allowed_paths_for(actions)
    ok, outside, protected = [], [], []
    for rel in changed:
        if rel.startswith(PROTECTED_PREFIXES):
            protected.append(rel)
        elif any(rel == a or (a.endswith("/") and rel.startswith(a)) for a in allowed):
            ok.append(rel)
        else:
            outside.append(rel)
    return ok, outside, protected


# =============================================================================
# Contexto de execução
# =============================================================================

_SAFE_FIELD_RE = re.compile(r"[^0-9A-Za-zÀ-ÿ_ .:/%+,()-]")
_SAFE_FIELD_DROP = (
    re.compile(r"<[^>]*>"),                                   # tags HTML
    re.compile(r"`[^`]*`"),                                   # code spans
    re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://\S*"),           # URLs com esquema
    re.compile(r"\bwww\.\S+", re.IGNORECASE),                 # URLs sem esquema
)


def safe_field(value: Any, max_len: int = 80) -> str:
    """Campo de notificação: números ou identificadores curtos. Nunca texto livre vindo de LLM ou de terceiros."""
    if isinstance(value, bool):
        return "sim" if value else "não"
    if isinstance(value, (int, float)):
        return f"{value:g}" if isinstance(value, float) else str(value)
    text = str(value)
    # Remove construções inteiras (não só os delimitadores), senão o conteúdo delas sobrevive:
    # `<script>`rm`</script>` viraria "scriptrm/script" e "http://a" passaria como link clicável.
    for pattern in _SAFE_FIELD_DROP:
        text = pattern.sub(" ", text)
    text = _SAFE_FIELD_RE.sub("", re.sub(r"\s+", " ", text))
    return re.sub(r" {2,}", " ", text).strip()[:max_len].strip()


NOTIFICATION_TEMPLATES: dict[str, str] = {
    "erro_rotina": "Zaedro: a rotina {rotina} terminou com erro ({tipo}). Veja Runs/{dia}-{rotina}.md.",
    "violacao_acao": "Zaedro: a rotina {rotina} tentou uma ação fora da lista permitida ({acao}) e foi interrompida.",
    "alteracao_fora_escopo": "Zaedro: a rotina {rotina} encontrou {n} arquivo(s) alterado(s) fora do escopo; nada disso foi commitado.",
    "alteracao_protegida": "Zaedro: {n} arquivo(s) protegido(s) mudaram durante a rotina {rotina}; nada foi commitado. Confira persona/ e o código.",
    "orcamento_bloqueado": "Zaedro: a rotina {rotina} não rodou; orçamento diário atingido (US$ {gasto} de {limite}).",
    "sem_execucao_ok": "Zaedro: a rotina {alvo} está sem execução bem-sucedida há mais de {horas} h.",
    "execucoes_com_erro": "Zaedro: {n} execução(ões) com erro nas últimas 24 h ({rotinas}).",
    "motor_trocou": "Zaedro: o motor de decisão mudou de {de} para {para} ({rotulados} feedbacks rotulados).",
    "llm_saude": "Zaedro: a chamada ao Claude na rotina {rotina} falhou na checagem de saúde ({motivo}).",
    "briefing_pronto": "Zaedro: briefing de {dia} pronto em Runs/. Inbox pendente: {inbox}. Feedbacks recentes: {feedbacks}.",
    "inbox_novos": "Zaedro: {n} novo(s) item(ns) na Inbox para sua aprovação ({rotina}).",
}


def render_notification(codigo: str, campos: dict[str, Any]) -> str:
    template = NOTIFICATION_TEMPLATES[codigo]
    return template.format(**{k: safe_field(v) for k, v in campos.items()})


class Contexto:
    def __init__(self, vault: Path, rotina: str, cfg: dict[str, Any], estado: Estado, *, dry_run: bool = False, now: datetime | None = None):
        self.vault = Path(vault)
        self.rotina = rotina
        self.cfg = cfg
        self.cfg_rotina = cfg["rotinas"][rotina]
        self.estado = estado
        self.dry_run = dry_run
        self.now = now or datetime.now()
        self.run_id = f"{self.now.strftime('%Y%m%dT%H%M%S')}-{rotina}-{uuid.uuid4().hex[:6]}"
        self.metricas: dict[str, Any] = {"itens": 0, "alertas": 0, "vetos": 0, "negacoes": 0, "custo_usd": 0.0, "tokens": 0}
        self.acoes: list[str] = []
        self.linhas: list[str] = []
        self.notificacoes: list[str] = []

    @property
    def dia(self) -> str:
        return self.now.strftime("%Y-%m-%d")

    def check_stop(self) -> None:
        if stop_requested(self.vault):
            raise Parado("arquivo STOP presente")

    def acao(self, nome: str) -> None:
        """Toda ação passa por aqui: kill switch + lista permitida."""
        self.check_stop()
        if nome not in self.cfg_rotina.get("acoes", []):
            raise AcaoNaoPermitida(nome)
        self.acoes.append(nome)

    def linha(self, texto: str) -> None:
        self.linhas.append(texto)

    def notificar(self, codigo: str, campos: dict[str, Any], *, nivel: str = "info", chave: str = "") -> bool:
        """Enfileira notificação (texto montado pelo Python a partir de template). `chave` torna a notificação idempotente."""
        self.acao("notificar")
        texto = render_notification(codigo, {"rotina": self.rotina, "dia": self.dia, **campos})
        item_hash = stable_hash("notif", self.rotina, codigo, chave or self.run_id)
        if nivel == "alerta":
            self.metricas["alertas"] += 1
        if self.dry_run:
            self.notificacoes.append(f"[{nivel}] {texto}")
            return True
        new = self.estado.queue_notification(item_hash, self.run_id, self.rotina, nivel, codigo, texto)
        if new:
            self.notificacoes.append(f"[{nivel}] {texto}")
        return new

    def inbox(self, titulo: str, corpo: str, *, item_chave: str, tipo: str, campos: dict[str, Any] | None = None) -> Path | None:
        """Cria um item na Inbox uma única vez por `item_chave` (idempotente entre execuções)."""
        self.acao("escrever_inbox")
        item_hash = stable_hash("inbox", tipo, item_chave)
        if self.estado.processed("inbox", item_hash):
            return None
        rel = f"Inbox/{self.dia}-{self.rotina}-{item_hash[:8]}.md"
        path = self.vault / rel
        fm = {
            "type": "inbox", "layer": "operacional", "status": "pendente", "origem": self.rotina, "tipo_item": tipo,
            "run_id": self.run_id, "item_hash": item_hash, "trust": "agent", "source": f"rotina_{self.rotina}",
            "derived": "true", "recorded_at": self.dia, "updated": self.dia,
        }
        for k, v in (campos or {}).items():
            fm[k] = safe_field(v, 120)
        lines = ["---"] + [f'{k}: "{v}"' if isinstance(v, str) and (":" in v or v == "") else f"{k}: {v}" for k, v in fm.items()] + ["---"]
        text = "\n".join(lines) + f"\n# {titulo}\n\n{corpo.strip()}\n\n## Como decidir\n- Aprovar: troque `status: pendente` por `status: aprovado` e aplique a mudança você mesmo (ou peça ao Zaedro numa sessão interativa).\n- Recusar: troque por `status: recusado`. O item não volta a ser criado.\n"
        if not self.dry_run:
            atomic_write_text(path, text)
            self.estado.mark_processed("inbox", item_hash, self.run_id)
        self.metricas["itens"] += 1
        return path


# =============================================================================
# Execução de uma rotina
# =============================================================================

RoutineFn = Callable[[Contexto], None]


def _append_run_note(ctx: Contexto, status: str, duracao: float, changed_ok: list[str]) -> str:
    rel = f"Runs/{ctx.dia}-{ctx.rotina}.md"
    path = ctx.vault / rel
    m = ctx.metricas
    section = [
        f"## Execução {ctx.run_id}",
        f"- **Status:** `{status}` · **Duração:** {duracao:.1f} s · **Custo estimado:** US$ {m['custo_usd']:.4f}",
        f"- **Itens:** {m['itens']} · **Alertas:** {m['alertas']} · **Vetos:** {m['vetos']} · **Negações:** {m['negacoes']} · **Tokens:** {m['tokens']}",
        f"- **Ações:** {', '.join(sorted(set(ctx.acoes))) or 'nenhuma'}",
        f"- **Arquivos alterados:** {', '.join(f'`{c}`' for c in changed_ok) or 'nenhum'}",
    ]
    if ctx.notificacoes:
        section.append("- **Notificações:**")
        section += [f"  - {n}" for n in ctx.notificacoes]
    if ctx.linhas:
        section += ["", *ctx.linhas]
    body = "\n".join(section) + "\n"
    if path.exists():
        existing = path.read_text(encoding="utf-8")
        if f"## Execução {ctx.run_id}" in existing:
            return rel
        text = existing.rstrip() + "\n\n" + body
    else:
        header = (
            "---\n"
            f"type: run\nlayer: operacional\nstatus: registrado\nrotina: {ctx.rotina}\ntrust: agent\nsource: rotina_{ctx.rotina}\n"
            f"derived: true\nrecorded_at: {ctx.dia}\nupdated: {ctx.dia}\n"
            "---\n"
            f"# Rotina {ctx.rotina} — {ctx.dia}\n\n"
            "> Relatório montado pelo wrapper em Python. Textos vindos de LLM aparecem marcados e já validados por schema.\n\n"
        )
        text = header + body
    atomic_write_text(path, text)
    return rel


def _git_commit(vault: Path, paths: list[str], message: str) -> str:
    if not paths or not (Path(vault) / ".git").exists():
        return ""
    try:
        subprocess.run(["git", "-C", str(vault), "add", "--", *paths], check=True, capture_output=True, timeout=60)
        res = subprocess.run(["git", "-C", str(vault), "commit", "-q", "-m", message, "--", *paths], capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            return ""
        return subprocess.run(["git", "-C", str(vault), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _log_jsonl(sdir: Path, record: dict[str, Any]) -> None:
    with open(sdir / "logs" / "rotinas.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def run_routine(
    nome: str,
    vault: Path,
    cfg: dict[str, Any],
    registry: dict[str, RoutineFn],
    *,
    dry_run: bool = False,
    now: datetime | None = None,
    notifier: Any = None,
) -> dict[str, Any]:
    vault = Path(vault).resolve()
    if nome not in cfg["rotinas"] or nome not in registry:
        raise KeyError(f"rotina desconhecida: {nome}")
    sdir = state_dir(vault)
    now = now or datetime.now()
    base = {"rotina": nome, "inicio": now.isoformat(), "dry_run": dry_run}

    if stop_requested(vault):
        rec = {**base, "status": "parada_stop"}
        _log_jsonl(sdir, rec)
        return rec

    with instance_lock(sdir / "locks" / f"{nome}.lock") as acquired:
        if not acquired:
            rec = {**base, "status": "ignorada_instancia_ativa"}
            _log_jsonl(sdir, rec)
            return rec
        estado = Estado(sdir / "estado.sqlite")
        try:
            return _run_locked(nome, vault, cfg, registry, estado, sdir, base, dry_run=dry_run, now=now, notifier=notifier)
        finally:
            estado.close()


def _run_locked(nome, vault, cfg, registry, estado: Estado, sdir: Path, base: dict, *, dry_run: bool, now: datetime, notifier: Any) -> dict[str, Any]:
    ctx = Contexto(vault, nome, cfg, estado, dry_run=dry_run, now=now)
    r = cfg["rotinas"][nome]

    if r["tipo"] == "llm":
        spent = estado.spent_on(ctx.dia)
        limit = float(cfg.get("orcamento_diario_usd", 0))
        if spent + float(r["orcamento_usd"]) > limit:
            if "notificar" in r.get("acoes", []):
                ctx.notificar("orcamento_bloqueado", {"gasto": round(spent, 2), "limite": limit}, nivel="alerta", chave=ctx.dia)
            rec = {**base, "run_id": ctx.run_id, "status": "bloqueada_orcamento", "gasto_dia": spent}
            _log_jsonl(sdir, rec)
            return rec

    if not dry_run:
        estado.start_run(ctx.run_id, nome, now)
    before = snapshot(vault)
    t0 = datetime.now()
    status, erro = "ok", ""
    try:
        registry[nome](ctx)
        if ctx.metricas["alertas"]:
            status = "ok_com_alertas"
    except Parado:
        status = "parada_stop"
    except AcaoNaoPermitida as exc:
        status, erro = "violacao_acao", f"ação não permitida: {exc}"
        _safe_notify(ctx, "violacao_acao", {"acao": str(exc)})
    except Exception as exc:  # noqa: BLE001 — qualquer falha vira status + alerta, nunca derruba o agendador
        status, erro = "erro", f"{type(exc).__name__}: {exc}"
        _safe_notify(ctx, "erro_rotina", {"tipo": type(exc).__name__})
        traceback.print_exc(file=sys.stderr)
    duracao = (datetime.now() - t0).total_seconds()

    changed = diff_snapshots(before, snapshot(vault))
    ok_paths, outside, protected = classify_changes(changed, r.get("acoes", []))
    if outside:
        _safe_notify(ctx, "alteracao_fora_escopo", {"n": len(outside)})
    if protected:
        status = "violacao_protegido"
        _safe_notify(ctx, "alteracao_protegida", {"n": len(protected)})

    commit = ""
    if not dry_run:
        if "escrever_runs" in r.get("acoes", []):
            run_rel = _append_run_note(ctx, status, duracao, ok_paths)
            ok_paths = sorted(set(ok_paths) | {run_rel})
        if "commit" in r.get("acoes", []) and not protected and status not in ("parada_stop",):
            commit = _git_commit(vault, ok_paths, f"rotina {nome}: {status} ({ctx.run_id})")
        _send_alerts(estado, notifier)

    resumo = {**ctx.metricas, "acoes": sorted(set(ctx.acoes)), "alterados": ok_paths, "fora_do_escopo": outside,
              "protegidos": protected, "commit": commit, "erro": erro}
    if not dry_run:
        estado.finish_run(ctx.run_id, datetime.now(), status, ctx.metricas["custo_usd"], resumo)
    rec = {**base, "run_id": ctx.run_id, "status": status, "duracao_s": round(duracao, 2), **resumo,
           "notificacoes": ctx.notificacoes, "linhas": ctx.linhas if dry_run else len(ctx.linhas)}
    _log_jsonl(sdir, rec)
    return rec


def _safe_notify(ctx: Contexto, codigo: str, campos: dict[str, Any]) -> None:
    """Alertas do próprio wrapper: só se a rotina pode notificar; nunca levantam exceção."""
    if "notificar" not in ctx.cfg_rotina.get("acoes", []):
        ctx.metricas["alertas"] += 1
        ctx.linha(f"- Alerta (sem permissão de notificar): {render_notification(codigo, {'rotina': ctx.rotina, 'dia': ctx.dia, **campos})}")
        return
    try:
        ctx.notificar(codigo, campos, nivel="alerta")
    except (Parado, AcaoNaoPermitida):
        ctx.metricas["alertas"] += 1


def _send_alerts(estado: Estado, notifier: Any) -> None:
    """Alertas saem na hora; o resto espera o resumo diário."""
    if notifier is None or not notifier.configured():
        return
    pend = estado.pending_notifications("alerta")
    sent: list[int] = []
    for row in pend:
        ok, _ = notifier.send(row["texto"])
        if ok:
            sent.append(int(row["id"]))
    if sent:
        estado.mark_sent(sent)


def window_overdue(last_ok: datetime | None, hours: float, now: datetime, first_run_grace: datetime | None = None) -> bool:
    """True se a última execução bem-sucedida é mais antiga que a janela (ou nunca houve, passada a carência)."""
    if last_ok is None:
        return first_run_grace is not None and now >= first_run_grace
    return now - last_ok > timedelta(hours=hours)
