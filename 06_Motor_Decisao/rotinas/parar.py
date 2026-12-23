"""
Kill switch das rotinas do Zaedro em 3 níveis (seção 4.5 do relatório).

    nível 1  .venv/Scripts/python.exe rotinas/parar.py 1            # cria STOP: nenhuma rotina inicia nem faz nova ação
             .venv/Scripts/python.exe rotinas/parar.py --retomar    # remove STOP
    nível 2  .venv/Scripts/python.exe rotinas/parar.py 2            # STOP + desativa as tarefas \\Zaedro\\ no Agendador
    nível 3  .venv/Scripts/python.exe rotinas/parar.py 3 --confirmar   # níveis 1 e 2 + apaga as variáveis do Telegram do usuário

O nível 3 não revoga o token no Telegram: depois dele, use /revoke no @BotFather para invalidar o token antigo.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
for p in (str(MOTOR_DIR), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agendador  # noqa: E402
import nucleo  # noqa: E402
from vault_io import resolve_vault  # noqa: E402


def level1(vault: Path) -> Path:
    stop = Path(vault) / nucleo.STOP_FILENAME
    stop.write_text(f"Rotinas do Zaedro paradas em {datetime.now().isoformat(timespec='seconds')}.\nApague este arquivo (ou rode parar.py --retomar) para retomar.\n", encoding="utf-8")
    return stop


def level2(cfg: dict, runner=subprocess.run) -> list[str]:
    out = []
    for cmd in agendador.schtasks_commands(cfg, "desativar"):
        res = runner(cmd, capture_output=True, text=True)
        out.append(f"{cmd[3]}: {'desativada' if res.returncode == 0 else 'não encontrada ou erro'}")
    return out


def level3(cfg: dict, runner=subprocess.run) -> list[str]:
    out = []
    for var in (cfg["telegram"]["token_env"], cfg["telegram"]["chat_env"]):
        res = runner(["reg", "delete", "HKCU\\Environment", "/v", var, "/f"], capture_output=True, text=True)
        out.append(f"{var}: {'removida' if res.returncode == 0 else 'não estava definida'}")
    out.append("Revogue também o token no Telegram: @BotFather -> /revoke.")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Kill switch das rotinas do Zaedro.")
    ap.add_argument("nivel", nargs="?", type=int, choices=[1, 2, 3])
    ap.add_argument("--retomar", action="store_true", help="Remove o arquivo STOP (não reativa tarefas nem credenciais).")
    ap.add_argument("--confirmar", action="store_true", help="Obrigatório no nível 3.")
    ap.add_argument("--vault", default=None)
    args = ap.parse_args(argv)
    vault = resolve_vault(args.vault).resolve()
    cfg = nucleo.load_config()
    if args.retomar:
        stop = vault / nucleo.STOP_FILENAME
        if stop.exists():
            stop.unlink()
        print("STOP removido. Tarefas desativadas continuam desativadas (agendador.py ativar --aplicar).")
        return 0
    if args.nivel is None:
        ap.print_usage(sys.stderr)
        return 2
    if args.nivel == 3 and not args.confirmar:
        print("Nível 3 apaga variáveis de ambiente do usuário; repita com --confirmar.", file=sys.stderr)
        return 2
    print(f"Nível 1: {level1(vault)}")
    if args.nivel >= 2:
        print("Nível 2:", *level2(cfg), sep="\n  ")
    if args.nivel >= 3:
        print("Nível 3:", *level3(cfg), sep="\n  ")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
