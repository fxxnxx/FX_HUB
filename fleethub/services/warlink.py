"""WarLink от Max Alekseyev: игровой туннель для WARDOGS, ARC Raiders и Dark and Darker.

FLEETHUB не меняет WarLink и не подключается к его серверам сам. Он скачивает
официальный WarLink.exe из релизов автора на GitHub (с проверкой sha256),
показывает версию и запускает программу. Всё остальное делает сам WarLink:
  • туннель Hysteria 2 до серверов автора — только для процессов игры;
  • свой zapret (winws2) для сайтов в «Комплексном режиме»;
  • обновление самого себя при каждом запуске.

Почему FLEETHUB ставит свой обход на паузу, пока WarLink открыт:
при подключении WarLink завершает все winws.exe (в том числе наш), а два обхода
одновременно обрабатывали бы одни и те же пакеты и мешали друг другу.

WarLink хранит настройки и журналы в папке warlink_core рядом с WarLink.exe.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
import subprocess
import urllib.error
from ctypes import wintypes
from pathlib import Path
from typing import Callable

import psutil

from fleethub import net, paths, system
from fleethub.log import log

REPO = "max-alekseyev/WarLink"
EXE = "WarLink.exe"
REPO_URL = f"https://github.com/{REPO}"
RELEASES_URL = f"{REPO_URL}/releases"
DISCUSSIONS_URL = f"{REPO_URL}/discussions"
DONATE_URL = "https://boosty.to/pld1n/donate"
GAMES = "WARDOGS, ARC Raiders, Dark and Darker"

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


class WarLinkError(Exception):
    pass


def file_version(path: Path) -> str:
    """Версия из свойств exe: «2.2.0» (WarLink пишет её в FileVersion при каждом релизе)."""
    try:
        ver = ctypes.WinDLL("version")
        ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
        ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                       ctypes.POINTER(wintypes.UINT)]
        size = ver.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return ""
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
            return ""
        ptr, length = ctypes.c_void_p(), wintypes.UINT()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)) or length.value < 16:
            return ""
        # VS_FIXEDFILEINFO: подпись, версия структуры, FileVersionMS, FileVersionLS, ...
        info = ctypes.cast(ptr, ctypes.POINTER(wintypes.DWORD * 4)).contents
        ms, ls = info[2], info[3]
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}"
    except OSError:
        return ""


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class WarLinkService:
    def __init__(self, settings):
        self.settings = settings
        self.dir: Path = paths.WARLINK_DIR
        self.exe: Path = self.dir / EXE

    # ---------- установка и версии ----------

    def is_installed(self) -> bool:
        return self.exe.exists()

    def version(self) -> str:
        return file_version(self.exe) if self.is_installed() else ""

    def latest_version(self) -> str:
        return net.latest_release_tag(REPO).lstrip("v")

    def path_warning(self) -> bool:
        """WarLink при каждом запуске предупреждает, если в пути есть кириллица или спецсимволы."""
        return any(re.match(r"[Ѐ-ӿ]", ch) or ch in "!#$%^&*~`'\"" for ch in str(self.dir))

    def download_and_install(self, tag: str | None = None,
                             progress: Callable[[int, int], None] | None = None) -> str:
        """Скачать WarLink.exe из релиза автора, сверить sha256 и положить в data/warlink."""
        if self.running_processes(ours=True):
            raise WarLinkError("Закройте WarLink — пока он открыт, файл занят")
        tag = tag or net.latest_release_tag(REPO)
        base = f"https://github.com/{REPO}/releases/download/{tag}/{EXE}"
        tmp = paths.CACHE / f"WarLink-{tag}.exe"
        log.info("Скачиваю WarLink %s", tag)
        expected = ""
        try:
            m = re.search(r"\b[0-9a-fA-F]{64}\b", net.get_text(base + ".sha256"))
            expected = m.group(0).lower() if m else ""
        except urllib.error.HTTPError as e:
            if e.code != 404:   # у старых релизов файла с суммой нет
                raise
        net.download(base, tmp, progress, timeout=60)
        try:
            if expected:
                actual = sha256_of(tmp)
                if actual != expected:
                    raise WarLinkError("Скачанный WarLink.exe повреждён (не совпала контрольная сумма). "
                                       "Попробуйте ещё раз")
            else:
                log.warning("WarLink %s: в релизе нет WarLink.exe.sha256 — проверка суммы пропущена", tag)
            self.dir.mkdir(parents=True, exist_ok=True)
            os.replace(tmp, self.exe)
        finally:
            tmp.unlink(missing_ok=True)
        # Остаток от самообновления WarLink (он переименовывает старый exe в .old)
        (self.dir / (EXE + ".old")).unlink(missing_ok=True)
        ver = self.version() or tag.lstrip("v")
        log.info("Установлен WarLink %s", ver)
        return ver

    # ---------- процессы ----------

    def running_processes(self, ours: bool = False) -> list[psutil.Process]:
        """Открытые WarLink.exe. ours=True — только запущенные из нашей папки."""
        procs = system.processes_by_name(EXE)
        if ours:
            procs = [p for p in procs if system.is_inside(system.process_exe(p), self.dir)]
        return procs

    def is_running(self) -> bool:
        return bool(self.running_processes())

    def tunnel_active(self) -> bool:
        """Подключён ли игровой туннель: sing-box.exe из папки warlink_core."""
        return any("warlink_core" in system.process_exe(p).lower()
                   for p in system.processes_by_name("sing-box.exe"))

    def launch(self) -> None:
        """Открыть WarLink. Если он уже открыт, сам WarLink покажет своё окно."""
        if not self.is_installed():
            raise WarLinkError("WarLink не установлен")
        # Отдельно от FLEETHUB: WarLink продолжит работать, даже если FLEETHUB закроют
        subprocess.Popen([str(self.exe)], cwd=self.dir, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)
        log.info("WarLink: запуск %s", self.exe)
