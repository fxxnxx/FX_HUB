"""Автозапуск с Windows через Планировщик задач.

Обычный ключ Run не подходит: FX_HUB нужны права администратора, и Windows
спрашивала бы UAC при каждом входе. Задача с «наивысшими правами» стартует
без вопросов. Создаётся из XML, чтобы отключить лимит 72 часа и запрет на батарее.
"""
from __future__ import annotations

import getpass
import os
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from fx_hub import paths, system

TASK_NAME = "FX_HUB"


def _command() -> tuple[str, str]:
    cmd = system.self_command("--autostart")
    return cmd[0], " ".join(f'"{c}"' if " " in c else c for c in cmd[1:])


def is_enabled() -> bool:
    res = system.run(["schtasks", "/Query", "/TN", TASK_NAME], timeout=15)
    return res.returncode == 0


def enable() -> None:
    exe, args = _command()
    domain = os.environ.get("USERDOMAIN", "")
    user = f"{domain}\\{getpass.getuser()}" if domain else getpass.getuser()
    xml = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>FX_HUB: zapret, TG WS Proxy и DNS</Description></RegistrationInfo>
  <Triggers>
    <LogonTrigger><Enabled>true</Enabled><UserId>{escape(user)}</UserId><Delay>PT5S</Delay></LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><UserId>{escape(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>5</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{escape(exe)}</Command><Arguments>{escape(args)}</Arguments><WorkingDirectory>{escape(str(paths.APP_ROOT))}</WorkingDirectory></Exec>
  </Actions>
</Task>"""
    with tempfile.NamedTemporaryFile("wb", suffix=".xml", delete=False) as f:
        f.write(xml.encode("utf-16"))
        xml_path = Path(f.name)
    try:
        res = system.run(["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(xml_path), "/F"], timeout=20)
        if res.returncode != 0:
            raise RuntimeError(system.decode(res.stderr or res.stdout).strip() or "schtasks: ошибка")
    finally:
        xml_path.unlink(missing_ok=True)


def disable() -> None:
    if is_enabled():
        system.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], timeout=15)
