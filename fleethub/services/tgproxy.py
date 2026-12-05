"""TG WS Proxy от Flowseal: локальный MTProto-прокси для Telegram.

Прокси — это Python-код Flowseal (runtime/tg-ws-proxy/proxy). FLEETHUB запускает
сам себя в фоновом режиме «--tg-proxy», который импортирует этот код и
передаёт ему параметры. Так прокси обновляется простой заменой папки.
"""
from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import threading
import time
import zipfile
from collections import deque
from pathlib import Path

import psutil

from fleethub import net, paths, system
from fleethub.log import log

REPO = "Flowseal/tg-ws-proxy"
WORKER_FLAG = "--tg-proxy"
CHECK_FLAG = "--tg-proxy-check"
KEEP_BACKUPS = 3
# Параметры, которые FLEETHUB передаёт прокси (см. args); новая версия обязана их понимать
USED_OPTIONS = ("--host", "--port", "--secret", "--buf-kb", "--pool-size", "--log-file",
                "--log-max-mb", "--dc-ip", "--no-cfproxy", "--fake-tls-domain")


class TgProxyError(Exception):
    pass


class TgProxyIncompatible(TgProxyError):
    """Версия прокси не может работать внутри этой сборки FLEETHUB (нужна новая FLEETHUB)."""


def read_version(folder: Path) -> str:
    """Версия TG WS Proxy в папке (__version__ в proxy/__init__.py)."""
    try:
        text = (folder / "proxy" / "__init__.py").read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else ""


class TgProxyService:
    def __init__(self, settings):
        self.settings = settings
        self.dir: Path = paths.TGPROXY_DIR
        self.proc: subprocess.Popen | None = None
        self.errors: deque[str] = deque(maxlen=30)

    # ---------- версии ----------

    def is_installed(self) -> bool:
        return (self.dir / "proxy" / "tg_ws_proxy.py").exists()

    def version(self) -> str:
        return read_version(self.dir)

    def latest_version(self) -> str:
        return net.latest_release_tag(REPO).lstrip("v")

    def download_and_install(self, tag: str | None = None, progress=None) -> str:
        tag = tag or net.latest_release_tag(REPO)
        url = f"https://codeload.github.com/{REPO}/zip/refs/tags/{tag}"
        zip_path = paths.CACHE / f"tg-ws-proxy-{tag}.zip"
        net.download(url, zip_path, progress)
        tmp = paths.CACHE / f"tg_unpack_{int(time.time())}"
        try:
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(tmp)
            root = next((p for p in [tmp, *tmp.glob("*")] if (p / "proxy" / "tg_ws_proxy.py").exists()), None)
            if not root:
                raise TgProxyError("В архиве нет proxy/tg_ws_proxy.py")
            return self.install_from_folder(root)
        finally:
            zip_path.unlink(missing_ok=True)
            shutil.rmtree(tmp, ignore_errors=True)

    def install_from_folder(self, src: Path, check: bool = True) -> str:
        """Поставить прокси из папки. Старая версия уходит в data/backups.

        check — сначала убедиться, что эта версия запустится внутри FLEETHUB. Иначе
        (например, Flowseal добавил новую библиотеку) рабочая версия остаётся на месте."""
        if check:
            problem = check_compat(src)
            if problem:
                raise TgProxyIncompatible(
                    f"TG WS Proxy {read_version(src)} не запустится в этой версии FLEETHUB: {problem}. "
                    f"Оставил рабочую версию {self.version()} — обновите FLEETHUB")
        was_running = self.is_running()
        self.stop()
        if self.dir.exists():
            backup = paths.BACKUPS / f"tg-ws-proxy-{self.version() or 'old'}-{time.strftime('%Y%m%d-%H%M%S')}"
            shutil.move(str(self.dir), backup)
            self._prune_backups()
        # Нужен только Python-код; exe с треем и документация не нужны
        shutil.copytree(src, self.dir, ignore=shutil.ignore_patterns(
            "bin", "docs", "packaging", "tests", ".github", "__pycache__", "*.exe", "Dockerfile"))
        ver = self.version()
        log.info("Установлен TG WS Proxy %s", ver)
        if was_running:
            self.start()
        return ver

    # ---------- резервные копии и другие версии ----------

    def backups(self) -> list[Path]:
        return sorted(paths.BACKUPS.glob("tg-ws-proxy-*"), key=lambda p: p.stat().st_mtime, reverse=True)

    def _prune_backups(self) -> None:
        for old in self.backups()[KEEP_BACKUPS:]:
            shutil.rmtree(old, ignore_errors=True)

    def restore_backup(self, backup: Path) -> str:
        """Вернуть версию из резервной копии (текущая сама уйдёт в резервные)."""
        tmp = paths.CACHE / f"tg_restore_{int(time.time())}"
        shutil.copytree(backup, tmp)
        try:
            ver = self.install_from_folder(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(backup, ignore_errors=True)
        return ver

    def release_tags(self) -> list[str]:
        return net.release_tags(REPO)

    # ---------- параметры ----------

    def link(self) -> str:
        host = self.settings.get("tg_host")
        if host in ("0.0.0.0", ""):
            host = "127.0.0.1"
        port = self.settings.get("tg_port")
        secret = self.settings.get("tg_secret")
        domain = (self.settings.get("tg_fake_tls_domain") or "").strip()
        if domain:
            return f"tg://proxy?server={host}&port={port}&secret=ee{secret}{domain.encode('ascii').hex()}"
        return f"tg://proxy?server={host}&port={port}&secret=dd{secret}"

    def args(self) -> list[str]:
        s = self.settings
        args = [
            "--host", s.get("tg_host"), "--port", str(s.get("tg_port")),
            "--secret", s.get("tg_secret"),
            "--buf-kb", str(s.get("tg_buf_kb")), "--pool-size", str(s.get("tg_pool_size")),
            "--log-file", str(paths.TGPROXY_LOG), "--log-max-mb", "2",
        ]
        for dc in s.get("tg_dc_ip") or []:
            args += ["--dc-ip", dc]
        if not s.get("tg_cfproxy"):
            args.append("--no-cfproxy")
        domain = (s.get("tg_fake_tls_domain") or "").strip()
        if domain:
            args += ["--fake-tls-domain", domain]
        return args

    # ---------- процессы ----------

    def _workers(self) -> list[psutil.Process]:
        found = []
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() not in ("python.exe", "pythonw.exe", "fleethub.exe"):
                continue
            try:
                cmd = p.cmdline() or []
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
            if WORKER_FLAG in cmd and any("fleethub" in c.lower() or c.lower().endswith("fleethub.exe") for c in cmd):
                found.append(p)
        return found

    def is_running(self) -> bool:
        if self.proc and self.proc.poll() is None:
            return True
        return bool(self._workers())

    def _port_owner(self, port: int) -> str:
        try:
            for c in psutil.net_connections(kind="tcp"):
                if c.laddr and c.laddr.port == port and c.status == psutil.CONN_LISTEN and c.pid:
                    return psutil.Process(c.pid).name()
        except (psutil.Error, OSError):
            pass
        return "другая программа"

    def start(self) -> None:
        if self.is_running():
            return
        if not self.is_installed():
            raise TgProxyError("TG WS Proxy не установлен")
        host, port = self.settings.get("tg_host"), int(self.settings.get("tg_port"))
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
            except OSError:
                raise TgProxyError(f"Порт {port} занят программой {self._port_owner(port)}. "
                                   "Закройте её или смените порт в разделе Telegram.") from None
        cmd = system.self_command(WORKER_FLAG, *self.args(), console=True)
        self.proc = subprocess.Popen(
            cmd, cwd=paths.APP_ROOT,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=system.CREATE_NO_WINDOW,
        )
        # stderr обязательно вычитывать, иначе буфер переполнится и прокси зависнет
        self.errors.clear()
        threading.Thread(target=self._drain, args=(self.proc,), daemon=True).start()
        log.info("TG WS Proxy: запуск на %s:%s", host, port)
        deadline = time.time() + 10
        while time.time() < deadline:
            if self.proc.poll() is not None:
                time.sleep(0.2)
                err = list(self.errors)[-3:]
                self.proc = None
                raise TgProxyError("Прокси не запустился: " + (" ".join(err) or "неизвестная ошибка"))
            try:
                with socket.create_connection(("127.0.0.1" if host == "0.0.0.0" else host, port), timeout=0.5):
                    return
            except OSError:
                time.sleep(0.25)
        self.stop()
        raise TgProxyError("Прокси не ответил за 10 секунд")

    def _drain(self, proc: subprocess.Popen) -> None:
        try:
            for raw in iter(proc.stderr.readline, b""):
                line = system.decode(raw).strip()
                if line:
                    self.errors.append(line)
        except (OSError, ValueError):
            pass

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            system.kill_tree(self.proc.pid)
            log.info("TG WS Proxy: остановлен")
        self.proc = None
        system.kill(self._workers())


def run_worker(argv: list[str]) -> None:
    """Фоновый режим: FLEETHUB --tg-proxy <параметры tg-ws-proxy>."""
    import os
    import sys

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    sys.path.insert(0, str(paths.TGPROXY_DIR))
    sys.argv = ["tg-ws-proxy", *argv]
    from proxy.tg_ws_proxy import main  # type: ignore[import-not-found]
    main()


def check_compat(folder: Path) -> str:
    """Запустить проверку версии из папки отдельным процессом FLEETHUB.
    Пустая строка — всё в порядке, иначе понятное описание проблемы."""
    paths.CACHE.mkdir(parents=True, exist_ok=True)
    result = paths.CACHE / f"tg_check_{os.getpid()}_{int(time.time() * 1000)}.txt"
    proc = None
    try:
        proc = subprocess.run(
            system.self_command(CHECK_FLAG, str(folder), str(result), console=True),
            cwd=paths.APP_ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            creationflags=system.CREATE_NO_WINDOW, timeout=90,
        )
        answer = result.read_text(encoding="utf-8").strip()
    except subprocess.TimeoutExpired:
        answer = "проверка не ответила за 90 секунд"
    except OSError:
        if proc is None:
            raise
        tail = system.decode(proc.stderr or b"").strip().splitlines()[-1:]
        answer = f"проверка завершилась с кодом {proc.returncode}" + (f" ({tail[0]})" if tail else "")
    finally:
        result.unlink(missing_ok=True)
    if answer != "ok":
        log.warning("TG WS Proxy из %s не прошёл проверку: %s", folder, answer)
    return "" if answer == "ok" else answer


def run_check(argv: list[str]) -> None:
    """Фоновый режим: FLEETHUB --tg-proxy-check <папка> <файл-ответ>.
    Импортирует прокси из папки так же, как run_worker, и сверяет параметры запуска."""
    import contextlib
    import io
    import sys

    folder, result = Path(argv[0]), Path(argv[1])
    try:
        sys.path.insert(0, str(folder))
        from proxy.tg_ws_proxy import main  # type: ignore[import-not-found]
        if (folder / "utils" / "logging_setup.py").exists():
            import utils.logging_setup  # type: ignore[import-not-found]  # noqa: F401 — его грузит --log-file
        sys.argv = ["tg-ws-proxy", "--help"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                main()
            except SystemExit:
                pass
        missing = [o for o in USED_OPTIONS if o not in out.getvalue()]
        answer = f"изменились параметры запуска (нет {', '.join(missing)})" if missing else "ok"
    except ModuleNotFoundError as e:
        answer = f"ей нужна библиотека {e.name}, которой нет внутри программы"
    except Exception as e:  # noqa: BLE001
        answer = f"{type(e).__name__}: {e}"
    result.write_text(answer, encoding="utf-8")
