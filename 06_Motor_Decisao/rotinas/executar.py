"""
Ponto de entrada das rotinas (chamado pelo Agendador de Tarefas do Windows).

    .venv/Scripts/python.exe rotinas/executar.py sync_dashboard
    .venv/Scripts/python.exe rotinas/executar.py --deterministicas
    .venv/Scripts/python.exe rotinas/executar.py briefing_diario --dry-run
    .venv/Scripts/python.exe rotinas/executar.py --listar
    .venv/Scripts/python.exe rotinas/executar.py --status

Códigos de saída: 0 ok; 1 erro ou violação; 2 parada pelo STOP, instância ativa ou orçamento.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
for p in (str(MOTOR_DIR), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import nucleo  # noqa: E402
import rotinas  # noqa: E402
from notificacao import TelegramNotifier  # noqa: E402
from vault_io import force_utf8_stdio, resolve_vault  # noqa: E402

EXIT = {"ok": 0, "ok_com_alertas": 0, "parada_stop": 2, "ignorada_instancia_ativa": 2, "bloqueada_orcamento": 2}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Executa rotinas autônomas do Zaedro com trava, kill switch, orçamento e log.")
    p.add_argument("rotina", nargs="?", help="Nome da rotina (veja --listar).")
    p.add_argument("--deterministicas", action="store_true", help="Roda em sequência as rotinas sem LLM.")
    p.add_argument("--dry-run", action="store_true", help="Calcula e descreve sem escrever, commitar nem enviar nada.")
    p.add_argument("--listar", action="store_true")
    p.add_argument("--status", action="store_true", help="Últimas execuções e fila de notificações.")
    p.add_argument("--vault", default=None)
    p.add_argument("--config", default=str(nucleo.CONFIG_PATH))
    return p


def show_status(vault: Path) -> dict:
    estado = nucleo.Estado(nucleo.state_dir(vault) / "estado.sqlite")
    try:
        runs = estado.conn.execute("SELECT rotina, inicio, status, custo_usd FROM runs ORDER BY inicio DESC LIMIT 15").fetchall()
        return {
            "stop": nucleo.stop_requested(vault),
            "ultimas_execucoes": [dict(r) for r in runs],
            "notificacoes_pendentes": len(estado.pending_notifications()),
        }
    finally:
        estado.close()


def main(argv: list[str] | None = None) -> int:
    force_utf8_stdio()
    args = build_parser().parse_args(argv)
    cfg = nucleo.load_config(Path(args.config))
    vault = resolve_vault(args.vault).resolve()
    if args.listar:
        print(json.dumps({n: {"tipo": r["tipo"], "agenda": r["agenda"], "descricao": r.get("descricao", "")} for n, r in cfg["rotinas"].items()},
                         ensure_ascii=False, indent=1))
        return 0
    if args.status:
        print(json.dumps(show_status(vault), ensure_ascii=False, indent=1))
        return 0
    names = list(rotinas.DETERMINISTIC_ORDER) if args.deterministicas else ([args.rotina] if args.rotina else [])
    if not names:
        build_parser().print_usage(sys.stderr)
        return 2
    notifier = TelegramNotifier(cfg["telegram"]["token_env"], cfg["telegram"]["chat_env"])
    worst = 0
    for name in names:
        rec = nucleo.run_routine(name, vault, cfg, rotinas.REGISTRY, dry_run=args.dry_run, notifier=notifier)
        print(json.dumps(rec, ensure_ascii=False))
        worst = max(worst, EXIT.get(rec["status"], 1))
        if rec["status"] == "parada_stop":
            break
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
