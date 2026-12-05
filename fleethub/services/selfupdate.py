"""Обновление самой программы через GitHub Releases.

Как это работает:
  1. В каждом релизе на GitHub лежат архив программы и latest.json
     (версия, ссылка на архив, контрольная сумма, список изменений).
  2. Программа читает github.com/<репо>/releases/latest/download/latest.json —
     эта постоянная ссылка всегда ведёт на последний релиз и не тратит лимит GitHub API.
  3. По кнопке «Обновить» архив скачивается, сверяется контрольная сумма и распаковывается
     в data/cache/update. Оттуда запускается НОВАЯ версия в режиме --apply-update:
     она ждёт, пока старая закроется, подменяет FLEETHUB.exe и _internal (с откатом при ошибке)
     и запускает обновлённую программу. Папка data не трогается.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import zipfile
from pathlib import Path

from fleethub import APP_VERSION, UPDATE_REPO, net, paths, system

DETACHED = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
APP_EXE = 'FLEETHUB.exe'
LEGACY_EXE = "FX_HUB.exe"
EXTRAS = ("licenses", "Прочитай меня.txt")   # обновляются вместе с программой, если есть в архиве


class UpdateError(Exception):
    pass


def supported() -> bool:
    """Самообновление работает только в собранной версии (exe)."""
    return paths.FROZEN and bool(UPDATE_REPO)


def manifest_url() -> str:
    return (os.environ.get("FLEETHUB_UPDATE_URL") or os.environ.get("FX_HUB_UPDATE_URL")
            or f"https://github.com/{UPDATE_REPO}/releases/latest/download/latest.json")


def check() -> dict | None:
    """Новая версия (данные из latest.json) или None, если обновлять нечего."""
    try:
        manifest = json.loads(net.get_text(manifest_url(), timeout=15))
    except urllib.error.HTTPError as e:
        if e.code == 404:        # релизов ещё нет
            return None
        raise
    if not isinstance(manifest, dict) or not manifest.get("version") or not manifest.get("url"):
        raise UpdateError("Файл latest.json в релизе заполнен неправильно")
    if net.version_key(str(manifest["version"])) <= net.version_key(APP_VERSION):
        return None
    return manifest


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download(manifest: dict, progress=None) -> Path:
    """Скачать и распаковать обновление. Возвращает папку с новым FLEETHUB.exe."""
    version = str(manifest["version"])
    folder = paths.CACHE / "update"
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / f"FLEETHUB-{version}.zip"
    net.download(manifest["url"], archive, progress, timeout=60)
    expected = str(manifest.get("sha256") or "").lower()
    if expected and sha256(archive) != expected:
        archive.unlink(missing_ok=True)
        raise UpdateError("Скачанный файл повреждён: не совпала контрольная сумма. Попробуйте ещё раз")
    stage = folder / version
    shutil.rmtree(stage, ignore_errors=True)
    try:
        with zipfile.ZipFile(archive) as z:
            z.extractall(stage)
    finally:
        archive.unlink(missing_ok=True)
    root = next((p.parent for p in stage.rglob(APP_EXE)), None)
    if not root or not (root / "_internal").is_dir():
        raise UpdateError("В архиве обновления нет программы")
    return root


def launch_apply(stage_root: Path, resume: bool) -> None:
    """Запустить новую версию в режиме установки. После этого программа должна закрыться."""
    args = [str(stage_root / APP_EXE), "--apply-update", str(paths.APP_ROOT), "--pid", str(os.getpid())]
    if resume:
        args.append("--resume")
    subprocess.Popen(args, cwd=stage_root, creationflags=DETACHED, close_fds=True)


def cleanup() -> None:
    """Удалить распакованные обновления (после успешного перезапуска)."""
    shutil.rmtree(paths.CACHE / "update", ignore_errors=True)


# ---------- безопасная подмена файлов ----------

def _remove(p: Path) -> None:
    shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)


def _retry(action, what: str, attempts: int = 30) -> None:
    """Windows и антивирус могут ещё пару секунд держать файлы после выхода программы."""
    for i in range(attempts):
        try:
            action()
            return
        except PermissionError:
            if i == attempts - 1:
                raise UpdateError(f"Не получилось обновить {what}: файл занят")
            time.sleep(1)


def install_program(src: Path, dst: Path, names: tuple[str, ...] = (APP_EXE, "_internal")) -> None:
    """Заменить программу (exe + _internal) в папке dst без риска её сломать.

    1. Новая версия целиком копируется рядом: FLEETHUB.exe.new, _internal.new.
    2. Старые файлы переименовываются в *.old, новые — на их место.
       Если на любом шаге ошибка — всё возвращается как было.
    3. *.old удаляются.
    """
    dst.mkdir(parents=True, exist_ok=True)
    for name in names:                                            # 1. подготовка
        s, new = src / name, dst / (name + ".new")
        _remove(new)
        shutil.copytree(s, new) if s.is_dir() else shutil.copy2(s, new)
    done: list[str] = []
    try:                                                          # 2. подмена
        for name in names:
            cur, old, new = dst / name, dst / (name + ".old"), dst / (name + ".new")
            _remove(old)
            if cur.exists():
                _retry(lambda c=cur, o=old: os.replace(c, o), name)
            _retry(lambda n=new, c=cur: os.replace(n, c), name)
            done.append(name)
    except BaseException:
        for name in reversed(names):                              # откат
            cur, old = dst / name, dst / (name + ".old")
            if old.exists():
                if cur.exists() and name in done:
                    _remove(cur)
                if not cur.exists():
                    os.replace(old, cur)
            _remove(dst / (name + ".new"))
        raise
    for name in names:                                            # 3. уборка
        _remove(dst / (name + ".old"))


# ---------- режим установки: FLEETHUB.exe --apply-update <папка> --pid <pid> ----------

def run_apply(argv: list[str]) -> None:
    import psutil

    target = Path(argv[0])
    pid = int(argv[argv.index("--pid") + 1]) if "--pid" in argv else 0
    resume = "--resume" in argv
    src = Path(sys.executable).resolve().parent
    logs = target / "data" / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    def say(text: str) -> None:
        with open(logs / "update.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%d.%m %H:%M:%S')}  {text}\n")

    ok = False
    try:
        say(f"Установка обновления {APP_VERSION} в {target}")
        if pid:
            try:
                psutil.Process(pid).wait(timeout=60)
            except psutil.NoSuchProcess:
                pass
        # Ждём обе версии из этой папки (например, фоновый Telegram-прокси)
        for _ in range(20):
            left = [p for name in (APP_EXE, LEGACY_EXE) for p in system.processes_by_name(name)
                    if system.is_inside(system.process_exe(p), target) and p.pid != os.getpid()]
            if not left:
                break
            time.sleep(0.5)
        else:
            system.kill(left)
        install_program(src, target)
        for extra in EXTRAS:
            s = src / extra
            if s.is_dir():
                shutil.copytree(s, target / extra, dirs_exist_ok=True)
            elif s.exists():
                shutil.copy2(s, target / extra)
        _retry(lambda: (target / LEGACY_EXE).unlink(missing_ok=True), LEGACY_EXE)
        ok = True
        say("Готово")
    except Exception as e:  # noqa: BLE001 — любая ошибка: старая версия остаётся рабочей
        say(f"Ошибка: {e!r}")
    launch_exe = APP_EXE if ok or not (target / LEGACY_EXE).exists() else LEGACY_EXE
    args = [str(target / launch_exe), "--after-update" if ok else "--update-failed"]
    if resume:
        args.append("--resume")
    # Обычно программа работает с правами администратора, и перезапуск их наследует.
    # Если прав нет (так бывает только при проверках) — не запрашивать их окном UAC.
    if not system.is_admin():
        args.append("--no-elevate")
    say("Запускаю " + " ".join(args[1:]))
    subprocess.Popen(args, cwd=target, creationflags=DETACHED, close_fds=True)
