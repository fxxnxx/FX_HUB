"""zapret от Flowseal (zapret-discord-youtube).

Как запускается стратегия:
  1. Свои списки из data/lists копируются в runtime/zapret/lists.
  2. Пишутся файлы настроек Flowseal (Game Filter, IPSet).
  3. Из выбранного general*.bat делается копия _fleethub_run.bat, где
     - убраны проверка службы и проверка обновлений Flowseal,
     - winws.exe / winws2.exe запускается не в отдельном окне, а прямо в этом cmd.
  4. cmd.exe запускается скрыто; весь вывод winws пишется в logs/zapret.log.
Команду winws собирает сам cmd по правилам Flowseal, поэтому любые новые
стратегии из обновлений работают без правок FLEETHUB.
"""
from __future__ import annotations

import filecmp
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from collections import deque
from pathlib import Path
from typing import Callable

import psutil

from fleethub import net, paths, system
from fleethub.log import log

REPO = "Flowseal/zapret-discord-youtube"
IPSET_URL = "https://raw.githubusercontent.com/Flowseal/zapret-discord-youtube/refs/heads/main/.service/ipset-service.txt"
RUN_BAT = "_fleethub_run.bat"
LEGACY_RUN_BAT = "_fxhub_run.bat"
IPSET_NONE = "203.0.113.113/32"
KEEP_BACKUPS = 3
WINWS_NAMES = ("winws.exe", "winws2.exe")

# Свои списки и заглушки: пустой список у Flowseal означает «всё подряд»
USER_LISTS = {
    "list-general-user.txt": "domain.example.abc",
    "list-exclude-user.txt": "domain.example.abc",
    "ipset-exclude-user.txt": IPSET_NONE,
}


class ZapretError(Exception):
    pass


class ConflictError(ZapretError):
    def __init__(self, items: list[str]):
        super().__init__("Уже работает другой обход:\n• " + "\n• ".join(items))
        self.items = items


def _natural_key(name: str) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def read_version(folder: Path) -> str:
    """Версия сборки Flowseal в папке (строка LOCAL_VERSION в service.bat)."""
    try:
        text = (folder / "service.bat").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    m = re.search(r'set\s+"LOCAL_VERSION=([^"]+)"', text)
    return m.group(1).strip() if m else ""


def _has_engine(folder: Path) -> bool:
    return any((folder / "bin" / name).exists() for name in WINWS_NAMES)


def bat_env() -> dict[str, str]:
    """Окружение для bat-файлов Flowseal: без проверки обновлений и с поиском
    команд в текущей папке (иначе «call service.bat» не находит файл)."""
    env = {k: v for k, v in os.environ.items() if k.lower() != "nodefaultcurrentdirectoryinexepath"}
    env["NO_UPDATE_CHECK"] = "1"
    return env


def strategy_label(filename: str) -> str:
    """«general (ALT9).bat» → «ALT9», «general.bat» → «general»."""
    stem = filename[:-4] if filename.lower().endswith(".bat") else filename
    m = re.fullmatch(r"general\s*\((.+)\)", stem, flags=re.I)
    return m.group(1) if m else stem


class ZapretService:
    def __init__(self, settings):
        self.settings = settings
        self.dir: Path = paths.ZAPRET_DIR
        self.proc: subprocess.Popen | None = None
        self.output: deque[str] = deque(maxlen=80)
        self.lock = threading.RLock()

    # ---------- установка и версии ----------

    def is_installed(self) -> bool:
        return _has_engine(self.dir) and (self.dir / "service.bat").exists()

    def version(self) -> str:
        return read_version(self.dir)

    def strategies(self) -> list[str]:
        if not self.dir.exists():
            return []
        names = [
            p.name for p in self.dir.glob("*.bat")
            if not p.name.lower().startswith("service") and p.name != RUN_BAT
        ]
        return sorted(names, key=lambda n: (n.lower() != "general.bat", _natural_key(strategy_label(n))))

    def latest_version(self) -> str:
        return net.latest_release_tag(REPO)

    def download_and_install(self, tag: str | None = None,
                             progress: Callable[[int, int], None] | None = None) -> str:
        tag = tag or self.latest_version()
        url = f"https://github.com/{REPO}/releases/download/{tag}/zapret-discord-youtube-{tag}.zip"
        zip_path = paths.CACHE / f"zapret-discord-youtube-{tag}.zip"
        log.info("Скачиваю Flowseal %s", tag)
        net.download(url, zip_path, progress)
        try:
            return self.install_from_zip(zip_path)
        finally:
            zip_path.unlink(missing_ok=True)

    def install_from_zip(self, zip_path: Path) -> str:
        tmp = paths.CACHE / f"zapret_unpack_{int(time.time())}"
        try:
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(tmp)
            root = self._find_root(tmp)
            if not root:
                raise ZapretError("В архиве нет service.bat и bin/winws.exe или bin/winws2.exe — это не сборка Flowseal")
            return self.install_from_folder(root)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    @staticmethod
    def _find_root(folder: Path) -> Path | None:
        for candidate in [folder, *folder.glob("*"), *folder.glob("*/*")]:
            if candidate.is_dir() and (candidate / "service.bat").exists() and _has_engine(candidate):
                return candidate
        return None

    def install_from_folder(self, src: Path) -> str:
        """Поставить сборку Flowseal из папки. Старая версия уходит в data/backups."""
        with self.lock:
            self.stop()
            self.stop_driver()
            if self.dir.exists():
                backup = paths.BACKUPS / f"zapret-{self.version() or 'old'}-{time.strftime('%Y%m%d-%H%M%S')}"
                try:
                    os.replace(self.dir, backup)
                    shutil.copytree(src, self.dir)
                except OSError:
                    # Какой-то файл занят (обычно драйвер WinDivert) — обновляем поверх
                    if not backup.exists():
                        shutil.copytree(self.dir, backup)
                    self._copy_over(src, self.dir)
                self._prune_backups()
            else:
                shutil.copytree(src, self.dir)
            (self.dir / "utils" / "check_updates.enabled").unlink(missing_ok=True)
            (self.dir / RUN_BAT).unlink(missing_ok=True)
            ver = self.version()
            log.info("Установлен Flowseal %s", ver)
            return ver

    @staticmethod
    def _copy_over(src: Path, dst: Path) -> None:
        for f in src.rglob("*"):
            target = dst / f.relative_to(src)
            if f.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            try:
                shutil.copy2(f, target)
            except PermissionError:
                if not (target.exists() and filecmp.cmp(f, target, shallow=False)):
                    raise ZapretError(f"Файл занят: {target.name}. Перезагрузите ПК и повторите обновление.")
        # стратегии, которых больше нет в новой версии
        for old in dst.glob("*.bat"):
            if not (src / old.name).exists():
                old.unlink(missing_ok=True)

    def backups(self) -> list[Path]:
        return sorted(paths.BACKUPS.glob("zapret-*"), key=lambda p: p.stat().st_mtime, reverse=True)

    def _prune_backups(self) -> None:
        for old in self.backups()[KEEP_BACKUPS:]:
            shutil.rmtree(old, ignore_errors=True)

    def restore_backup(self, backup: Path) -> str:
        """Вернуть версию из резервной копии (текущая сама уйдёт в резервные)."""
        tmp = paths.CACHE / f"rollback_{int(time.time())}"
        shutil.copytree(backup, tmp)
        try:
            ver = self.install_from_folder(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)
        return ver

    def release_tags(self) -> list[str]:
        return net.release_tags(REPO)

    # ---------- настройки Flowseal ----------

    def prepare(self) -> None:
        lists = self.dir / "lists"
        lists.mkdir(parents=True, exist_ok=True)
        for name, placeholder in USER_LISTS.items():
            user_file = paths.LISTS / name
            content = user_file.read_text(encoding="utf-8", errors="ignore") if user_file.exists() else ""
            entries = [l for l in content.splitlines() if l.strip() and not l.strip().startswith("#")]
            if not entries:
                content = content.rstrip("\n") + ("\n" if content.strip() else "") + placeholder + "\n"
            (lists / name).write_text(content, encoding="utf-8")
        (self.dir / "utils").mkdir(exist_ok=True)
        (self.dir / "utils" / "check_updates.enabled").unlink(missing_ok=True)
        self._write_game_filter()
        try:
            self.apply_ipset_mode(self.settings.get("zapret_ipset_mode"))
        except ZapretError as e:
            log.warning("IPSet: %s", e)
        # Flowseal включает TCP timestamps (нужно для fooling=ts) перед каждым запуском
        try:
            system.run(["netsh", "interface", "tcp", "set", "global", "timestamps=enabled"], timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass

    def _write_game_filter(self) -> None:
        flag = self.dir / "utils" / "game_filter.enabled"
        mode = self.settings.get("zapret_game_filter")
        if mode not in ("all", "tcp", "udp"):
            flag.unlink(missing_ok=True)
            return
        service = (self.dir / "service.bat").read_text(encoding="utf-8", errors="ignore")
        if "GameFilterTCPRange" in service:  # формат Flowseal 1.10.3+
            tcp = self.settings.get("zapret_game_tcp_range") or "1024-65535"
            udp = self.settings.get("zapret_game_udp_range") or "1024-65535"
            text = f"mode={mode}\r\ntcp={tcp}\r\nudp={udp}\r\n"
        else:
            text = f"{mode}\r\n"
        flag.write_bytes(text.encode("ascii"))

    def ipset_mode(self) -> str:
        f = self.dir / "lists" / "ipset-all.txt"
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return "any"
        if not text.strip():
            return "any"
        return "none" if IPSET_NONE in text else "loaded"

    def apply_ipset_mode(self, mode: str) -> None:
        lists = self.dir / "lists"
        f = lists / "ipset-all.txt"
        backup = lists / "ipset-all.txt.backup"
        if self.ipset_mode() == "loaded" and f.exists():
            shutil.copyfile(f, backup)  # не теряем полный список
        if mode == "loaded":
            if not backup.exists():
                raise ZapretError("Полного IPSet-списка нет — нажмите «Обновить IPSet-список»")
            shutil.copyfile(backup, f)
        elif mode == "none":
            f.write_text(IPSET_NONE + "\n", encoding="utf-8")
        else:
            f.write_text("", encoding="utf-8")

    def update_ipset(self) -> int:
        tmp = paths.CACHE / "ipset-service.txt"
        net.download(IPSET_URL, tmp)
        lines = [l for l in tmp.read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip()]
        if len(lines) < 10:
            raise ZapretError("Скачанный IPSet-список подозрительно пустой, оставил старый")
        lists = self.dir / "lists"
        shutil.copyfile(tmp, lists / "ipset-all.txt.backup")
        if self.settings.get("zapret_ipset_mode") == "loaded":
            shutil.copyfile(tmp, lists / "ipset-all.txt")
        tmp.unlink(missing_ok=True)
        return len(lines)

    # ---------- процессы ----------

    def running_processes(self) -> list[psutil.Process]:
        """winws из нашей папки (даже если FLEETHUB перезапускался)."""
        return [p for name in WINWS_NAMES for p in system.processes_by_name(name)
                if system.is_inside(system.process_exe(p), self.dir)]

    def is_running(self) -> bool:
        return bool(self.running_processes())

    def foreign_bypass(self) -> list[str]:
        """Короткие описания чужих обходов, которые сейчас работают."""
        items: list[str] = []
        old_hub = bool(system.processes_by_name("Zapret_Hub.exe"))
        if old_hub:
            items.append("другая программа обхода")
        for name in WINWS_NAMES:
            for p in system.processes_by_name(name):
                exe = system.process_exe(p)
                if system.is_inside(exe, self.dir):
                    continue
                if old_hub and "zapret_hub" in exe.lower():
                    continue  # это winws самого старого Hub — уже учтён
                if "warlink_core" in exe.lower():
                    continue  # winws2 от WarLink: пока он открыт, наш обход и так на паузе
                where = Path(exe).parent.name if exe else "другой программы"
                items.append(f"{name} из папки «{where}»")
        try:
            if psutil.win_service_get("zapret").status() == "running":
                items.append("служба Windows «zapret» от service.bat")
        except Exception:  # службы нет
            pass
        return items

    def stop_foreign(self) -> None:
        system.kill(system.processes_by_name("Zapret_Hub.exe"))
        foreign = [p for n in WINWS_NAMES for p in system.processes_by_name(n)
                   if not system.is_inside(system.process_exe(p), self.dir)
                   and "warlink_core" not in system.process_exe(p).lower()]
        system.kill(foreign)
        try:
            if psutil.win_service_get("zapret").status() == "running":
                system.run(["sc", "stop", "zapret"], timeout=15)
        except Exception:
            pass
        # Драйвер WinDivert мог остаться загруженным из папки другой программы
        self.stop_driver()

    def stop_driver(self) -> None:
        """Выгрузить драйвер WinDivert, чтобы можно было заменить файлы."""
        for svc in ("WinDivert", "WinDivert14"):
            try:
                system.run(["sc", "stop", svc], timeout=10)
            except (OSError, subprocess.SubprocessError):
                pass

    def fix_driver_service(self) -> None:
        """WarLink переписывает службу WinDivert на драйвер из своей папки. Если этой папки
        больше нет, winws не запустится — удаляем запись, WinDivert создаст её заново."""
        import winreg
        for svc in ("WinDivert", "WinDivert14"):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{svc}") as k:
                    image = str(winreg.QueryValueEx(k, "ImagePath")[0])
            except OSError:
                continue
            driver = image[4:] if image.startswith("\\??\\") else image
            if driver and not Path(driver).exists():
                log.warning("Служба %s указывает на удалённый драйвер %s — пересоздаю", svc, driver)
                for cmd in (["sc", "stop", svc], ["sc", "delete", svc]):
                    try:
                        system.run(cmd, timeout=10)
                    except (OSError, subprocess.SubprocessError):
                        pass

    def build_run_bat(self, strategy: str) -> Path:
        src = self.dir / strategy
        text = src.read_bytes().decode("utf-8", errors="surrogateescape")
        out = []
        for line in text.splitlines():
            low = line.strip().lower()
            if low.startswith("call service.bat status_zapret") or low.startswith("call service.bat check_updates"):
                continue
            if low.startswith("start ") and re.search(r"winws2?\.exe", low):
                line = re.sub(r'^\s*start\s+"[^"]*"\s+(?:/min\s+)?', "", line, flags=re.I)
            out.append(line)
        dst = self.dir / RUN_BAT
        dst.write_bytes(("\r\n".join(out) + "\r\n").encode("utf-8", errors="surrogateescape"))
        (self.dir / LEGACY_RUN_BAT).unlink(missing_ok=True)
        return dst

    def command_length(self, strategy: str) -> int:
        """Примерная длина команды winws после подстановки путей.
        У cmd.exe предел 8191 символ — при глубокой папке длинные стратегии не влезут."""
        text = (self.dir / strategy).read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'winws2?\.exe"(.*)$', re.sub(r"\^\r?\n", " ", text), re.S)
        if not m:
            return 0
        cmd = m.group(1)
        root = len(str(self.dir)) + 7
        return len(cmd) + (cmd.count("%BIN%") + cmd.count("%LISTS%") + cmd.count("%LUA%")) * root

    def start(self, strategy: str, force: bool = False) -> None:
        with self.lock:
            if not self.is_installed():
                raise ZapretError("Стратегии Flowseal не установлены")
            if not (self.dir / strategy).exists():
                raise ZapretError(f"Стратегия «{strategy_label(strategy)}» не найдена")
            if self.command_length(strategy) > 8100:
                raise ZapretError("Путь к папке FLEETHUB слишком длинный для этой стратегии (предел Windows — "
                                  "8191 символ в команде). Перенесите папку ближе к корню диска, например C:\\FLEETHUB")
            self.stop()
            foreign = self.foreign_bypass()
            if foreign:
                if not force:
                    raise ConflictError(foreign)
                self.stop_foreign()
                time.sleep(0.5)
            self.fix_driver_service()
            self.prepare()
            bat = self.build_run_bat(strategy)
            env = bat_env()
            paths.LOGS.mkdir(parents=True, exist_ok=True)
            logf = open(paths.ZAPRET_LOG, "w", encoding="utf-8")
            logf.write(f"=== {time.strftime('%d.%m.%Y %H:%M:%S')}  {strategy} (Flowseal {self.version()})\n")
            logf.flush()
            self.output.clear()
            self.proc = subprocess.Popen(
                ["cmd.exe", "/d", "/c", str(bat)],
                cwd=self.dir, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=system.CREATE_NO_WINDOW,
            )
            threading.Thread(target=self._pump, args=(self.proc, logf), daemon=True).start()
            log.info("Zapret: запуск %s", strategy)
            if not self._wait_started(self.proc):
                tail = "\n".join(list(self.output)[-6:]) or "winws сразу завершился"
                self.stop()
                raise ZapretError(f"winws не запустился:\n{tail}")

    def _pump(self, proc: subprocess.Popen, logf) -> None:
        try:
            for raw in iter(proc.stdout.readline, b""):
                line = system.decode(raw).rstrip()
                if not line:
                    continue
                self.output.append(line)
                logf.write(line + "\n")
                logf.flush()
        except (OSError, ValueError):
            pass
        finally:
            logf.close()

    def _wait_started(self, proc: subprocess.Popen, timeout: float = 8) -> bool:
        deadline = time.time() + timeout
        seen_since = None
        while time.time() < deadline:
            if proc.poll() is not None:
                return False
            if any("capture is started" in l for l in self.output):
                return True
            if self.running_processes():
                seen_since = seen_since or time.time()
                if time.time() - seen_since > 2.5:
                    return True
            time.sleep(0.15)
        return proc.poll() is None and self.is_running()

    def stop(self) -> None:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                system.kill_tree(self.proc.pid)
                log.info("Zapret: остановлен")
            self.proc = None
            leftovers = self.running_processes()
            if leftovers:
                system.kill(leftovers)
