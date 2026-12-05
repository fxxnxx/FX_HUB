"""Работа с Windows: права администратора, скрытый запуск команд, процессы."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

from fleethub import paths

CREATE_NO_WINDOW = 0x08000000


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except OSError:
        return False


def self_command(*args: str, console: bool = False) -> list[str]:
    """Команда для запуска самой программы (exe или python -m fleethub)."""
    if paths.FROZEN:
        return [sys.executable, *args]
    exe = Path(sys.executable)
    # Для фоновых задач нужен python.exe (у pythonw.exe нет stdout)
    if console and exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    elif not console and exe.name.lower() == "python.exe" and exe.with_name("pythonw.exe").exists():
        exe = exe.with_name("pythonw.exe")
    return [str(exe), "-m", "fleethub", *args]


def relaunch_as_admin(args: list[str]) -> bool:
    """Перезапуск с запросом прав администратора (UAC). True — если окно UAC принято."""
    cmd = self_command(*args)
    params = subprocess.list2cmdline(cmd[1:])
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", cmd[0], params, str(paths.APP_ROOT), 1)
    return rc > 32


def run(cmd: list[str] | str, timeout: float = 30, cwd: str | Path | None = None) -> subprocess.CompletedProcess:
    """Запустить команду без окна и дождаться результата."""
    return subprocess.run(
        cmd,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )


def has_protocol_handler(scheme: str) -> bool:
    """Есть ли программа для ссылок вида scheme:// (tg:// ставит Telegram Desktop).
    Спрашиваем Windows так же, как она сама ищет, чем открыть ссылку."""
    from ctypes import wintypes
    try:
        query = ctypes.windll.shlwapi.AssocQueryStringW
    except (AttributeError, OSError):
        return False
    query.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPWSTR,
                      ctypes.POINTER(wintypes.DWORD)]
    query.restype = ctypes.c_long

    def ask(kind: int) -> str | None:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        return buf.value if query(0x1000, kind, scheme, None, buf, ctypes.byref(size)) == 0 else None  # IS_PROTOCOL

    exe = ask(2)                          # ASSOCSTR_EXECUTABLE
    if exe:
        # После удаления Telegram запись в реестре иногда остаётся — проверяем сам exe
        return not os.path.isabs(exe) or os.path.exists(exe)
    return bool(ask(21))                  # ASSOCSTR_APPID — версия из Microsoft Store


def telegram_link(url: str) -> str:
    """Ссылку t.me открыть в приложении Telegram, если оно установлено, иначе — в браузере."""
    import re
    m = re.match(r"https?://(?:www\.)?t(?:elegram)?\.me/(.+?)/?$", url)
    if not m or not has_protocol_handler("tg"):
        return url
    path = m.group(1)
    if path.startswith("+") or path.startswith("joinchat/"):
        return "tg://join?invite=" + path.split("/")[-1].lstrip("+")
    channel, _, post = path.partition("/")
    return f"tg://resolve?domain={channel}" + (f"&post={post}" if post.isdigit() else "")


# ---------- файл hosts ----------

HOSTS_FILE = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "drivers" / "etc" / "hosts"


def hosts_read() -> str:
    try:
        raw = HOSTS_FILE.read_bytes()
    except FileNotFoundError:
        return ""
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def hosts_set_block(begin: str, end: str, lines: list[str]) -> None:
    """Заменить в hosts свой блок между метками begin и end (пустой список — убрать блок).
    Остальные строки файла не трогаем. После записи сбрасываем кэш DNS, чтобы сработало сразу."""
    text = hosts_read()
    kept, inside = [], False
    for line in text.splitlines():
        if line.strip() == begin:
            inside = True
        elif line.strip() == end:
            inside = False
        elif not inside:
            kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    if lines:
        kept += ["", begin, *lines, end]
    new = "\r\n".join(kept) + "\r\n" if kept else ""
    if new != text:
        _hosts_write(new)


# Стандартный hosts чистой Windows: только комментарии, ни одной записи
HOSTS_DEFAULT = """# Copyright (c) 1993-2009 Microsoft Corp.
#
# This is a sample HOSTS file used by Microsoft TCP/IP for Windows.
#
# This file contains the mappings of IP addresses to host names. Each
# entry should be kept on an individual line. The IP address should
# be placed in the first column followed by the corresponding host name.
# The IP address and the host name should be separated by at least one
# space.
#
# Additionally, comments (such as these) may be inserted on individual
# lines or following the machine name denoted by a '#' symbol.
#
# For example:
#
#      102.54.94.97     rhino.acme.com          # source server
#       38.25.63.10     x.acme.com              # x client host

# localhost name resolution is handled within DNS itself.
#	127.0.0.1       localhost
#	::1             localhost
""".replace("\n", "\r\n")


def _hosts_write(data: str | bytes) -> None:
    try:
        HOSTS_FILE.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    except PermissionError as e:
        raise OSError("Файл hosts защищён от записи — возможно, его охраняет антивирус") from e
    powershell("Clear-DnsClientCache", timeout=20)   # чтобы изменения сработали сразу


def hosts_stats(begin: str, end: str, legacy: tuple[str, str] | None = None) -> tuple[int, int]:
    """Сколько в hosts записей: (в блоках программы, остальных). Комментарии и пустые строки не в счёт."""
    begins = {begin}
    ends = {end}
    if legacy:
        begins.add(legacy[0])
        ends.add(legacy[1])
    ours = others = 0
    inside = False
    for line in hosts_read().splitlines():
        s = line.strip()
        if s in begins:
            inside = True
        elif s in ends:
            inside = False
        elif s and not s.startswith("#"):
            if inside:
                ours += 1
            else:
                others += 1
    return ours, others


def hosts_backup(backup_dir: Path) -> Path:
    """Сохранить копию hosts перед удалением записей. Возвращает путь копии."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / time.strftime("hosts-%Y%m%d-%H%M%S.txt")
    backup.write_bytes(HOSTS_FILE.read_bytes() if HOSTS_FILE.exists() else b"")
    return backup


def hosts_reset(backup_dir: Path) -> Path:
    """Вернуть hosts к виду чистой Windows. Прежний файл сохраняется копией — её путь и возвращаем."""
    backup = hosts_backup(backup_dir)
    _hosts_write(HOSTS_DEFAULT)
    return backup


def hosts_backups(backup_dir: Path) -> list[Path]:
    """Копии hosts, сделанные кнопкой «Очистить», новые первыми."""
    return sorted(backup_dir.glob("hosts-*.txt"), reverse=True)


def hosts_restore(backup: Path) -> str:
    """Вернуть hosts из копии байт в байт. Возвращает восстановленный текст."""
    _hosts_write(backup.read_bytes())
    return hosts_read()


def decode(data: bytes) -> str:
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def powershell(script: str, timeout: float = 30) -> tuple[int, str, str]:
    """Выполнить PowerShell-скрипт, вывод в UTF-8."""
    full = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; $ErrorActionPreference='Stop'; " + script
    res = run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", full],
        timeout=timeout,
    )
    return res.returncode, res.stdout.decode("utf-8", errors="replace"), res.stderr.decode("utf-8", errors="replace")


def ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


# ---------- процессы ----------

def processes_by_name(name: str) -> list[psutil.Process]:
    result = []
    for p in psutil.process_iter(["name"]):
        try:
            if (p.info["name"] or "").lower() == name.lower():
                result.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return result


def process_exe(p: psutil.Process) -> str:
    try:
        return p.exe() or ""
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        return ""


def kill_tree(pid: int, timeout: float = 5) -> None:
    try:
        parent = psutil.Process(pid)
    except psutil.NoSuchProcess:
        return
    procs = parent.children(recursive=True) + [parent]
    for p in procs:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    psutil.wait_procs(procs, timeout=timeout)


def kill(procs: list[psutil.Process], timeout: float = 5) -> None:
    for p in procs:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    psutil.wait_procs(procs, timeout=timeout)


def is_inside(path: str, folder: Path) -> bool:
    if not path:
        return False
    try:
        return Path(path).resolve().is_relative_to(folder.resolve())
    except (OSError, ValueError):
        return False


def open_path(path: str | Path) -> None:
    os.startfile(str(path))  # noqa: S606 — открыть в проводнике
