"""
Configuração do Agendador de Tarefas do Windows para as rotinas do Zaedro (Fase 8).

    .venv/Scripts/python.exe rotinas/agendador.py gerar                 # escreve rotinas/agendador/*.xml
    .venv/Scripts/python.exe rotinas/agendador.py instalar              # mostra os comandos (não aplica)
    .venv/Scripts/python.exe rotinas/agendador.py instalar --aplicar    # registra em \\Zaedro\\
    .venv/Scripts/python.exe rotinas/agendador.py desativar --aplicar   # kill switch nível 2
    .venv/Scripts/python.exe rotinas/agendador.py status

Cada tarefa: não inicia segunda instância (IgnoreNew), tem limite de tempo, recupera execuções perdidas
(StartWhenAvailable), roda só com o usuário logado (InteractiveToken, sem guardar senha) e não acorda o PC
por padrão (`--acordar` liga WakeToRun).
"""
from __future__ import annotations

import argparse
import getpass
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
MOTOR_DIR = HERE.parent
for p in (str(MOTOR_DIR), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import nucleo  # noqa: E402

TASK_FOLDER = "\\Zaedro\\"
XML_DIR = HERE / "agendador"
PYTHON_EXE = MOTOR_DIR / ".venv" / "Scripts" / "python.exe"
EXECUTAR = HERE / "executar.py"
# schtasks escreve na página de código OEM do console (cp850 em pt-BR: "ÊXITO"), não em UTF-8.
SCHTASKS_ENCODING = "oem" if sys.platform == "win32" else "utf-8"
DAYS = {"SUN": "Sunday", "MON": "Monday", "TUE": "Tuesday", "WED": "Wednesday", "THU": "Thursday", "FRI": "Friday", "SAT": "Saturday"}


def _iso_duration(seconds: int) -> str:
    minutes = max(1, (int(seconds) + 59) // 60)
    return f"PT{minutes}M"


def trigger_xml(agenda: dict, start_day: date) -> str:
    d = start_day.isoformat()
    if "diaria" in agenda:
        return (f"<CalendarTrigger><StartBoundary>{d}T{agenda['diaria']}:00</StartBoundary><Enabled>true</Enabled>"
                "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>")
    if "semanal" in agenda:
        day, hhmm = agenda["semanal"].split()
        return (f"<CalendarTrigger><StartBoundary>{d}T{hhmm}:00</StartBoundary><Enabled>true</Enabled>"
                f"<ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek><{DAYS[day.upper()]} /></DaysOfWeek></ScheduleByWeek></CalendarTrigger>")
    if "a_cada_horas" in agenda:
        h = int(agenda["a_cada_horas"])
        return (f"<CalendarTrigger><StartBoundary>{d}T00:15:00</StartBoundary><Enabled>true</Enabled>"
                f"<Repetition><Interval>PT{h}H</Interval><Duration>P1D</Duration><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>"
                "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>")
    raise ValueError(f"agenda inválida: {agenda}")


def task_xml(nome: str, rotina: dict, *, user: str, wake: bool = False, start_day: date | None = None) -> str:
    start_day = start_day or date.today()
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>{escape(user)}</Author>
    <Description>{escape("Zaedro — rotina " + nome + ": " + rotina.get("descricao", ""))}</Description>
    <URI>{escape(TASK_FOLDER + nome)}</URI>
  </RegistrationInfo>
  <Triggers>{trigger_xml(rotina["agenda"], start_day)}</Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>{"true" if wake else "false"}</WakeToRun>
    <ExecutionTimeLimit>{_iso_duration(int(rotina.get("timeout_s", 600)) + 120)}</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(str(PYTHON_EXE))}</Command>
      <Arguments>{escape(f'"{EXECUTAR}" {nome}')}</Arguments>
      <WorkingDirectory>{escape(str(MOTOR_DIR))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def current_user() -> str:
    domain = os.environ.get("USERDOMAIN", "")
    user = os.environ.get("USERNAME") or getpass.getuser()
    return f"{domain}\\{user}" if domain else user


def generate(cfg: dict, *, wake: bool = False, out_dir: Path = XML_DIR, user: str | None = None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    user = user or current_user()
    paths = []
    for nome, rotina in cfg["rotinas"].items():
        p = out_dir / f"{nome}.xml"
        p.write_text(task_xml(nome, rotina, user=user, wake=wake), encoding="utf-16")
        paths.append(p)
    return paths


def schtasks_commands(cfg: dict, action: str) -> list[list[str]]:
    cmds = []
    for nome in cfg["rotinas"]:
        tn = TASK_FOLDER + nome
        if action == "instalar":
            cmds.append(["schtasks", "/Create", "/TN", tn, "/XML", str(XML_DIR / f"{nome}.xml"), "/F"])
        elif action == "desativar":
            cmds.append(["schtasks", "/Change", "/TN", tn, "/DISABLE"])
        elif action == "ativar":
            cmds.append(["schtasks", "/Change", "/TN", tn, "/ENABLE"])
        elif action == "remover":
            cmds.append(["schtasks", "/Delete", "/TN", tn, "/F"])
    return cmds


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Agendador de Tarefas do Windows para as rotinas do Zaedro.")
    ap.add_argument("acao", choices=["gerar", "instalar", "desativar", "ativar", "remover", "status"])
    ap.add_argument("--aplicar", action="store_true", help="Executa os comandos schtasks (sem isso, só mostra).")
    ap.add_argument("--acordar", action="store_true", help="Liga WakeToRun nas tarefas geradas.")
    args = ap.parse_args(argv)
    cfg = nucleo.load_config()
    if args.acao == "gerar":
        for p in generate(cfg, wake=args.acordar):
            print(p)
        return 0
    if args.acao == "status":
        res = subprocess.run(["schtasks", "/Query", "/TN", TASK_FOLDER, "/FO", "LIST"], capture_output=True, text=True, encoding=SCHTASKS_ENCODING, errors="replace")
        print(res.stdout or res.stderr)
        return res.returncode
    if args.acao == "instalar":
        generate(cfg, wake=args.acordar)
    rc = 0
    for cmd in schtasks_commands(cfg, args.acao):
        if not args.aplicar:
            print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
            continue
        res = subprocess.run(cmd, capture_output=True, text=True, encoding=SCHTASKS_ENCODING, errors="replace")
        print(f"{cmd[3]}: {'ok' if res.returncode == 0 else (res.stderr or res.stdout).strip()}")
        rc = rc or res.returncode
    if not args.aplicar:
        print("(nada aplicado; repita com --aplicar)")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
