"""Сборка FLEETHUB.exe через PyInstaller.

  build.bat              собрать программу в build\\dist\\FLEETHUB (для проверки)
  build.bat --release    собрать и подготовить версию для GitHub в ..\\Release:
                         архив программы (без личных данных) + latest.json для обновлялки
  build.bat --app        собрать и поставить личную копию в ..\\App (папка App\\data не трогается)
  --no-build             не пересобирать, взять уже собранное (вместе с --release или --app)
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fleethub import APP_VERSION, UPDATE_REPO  # noqa: E402
from fleethub.services.selfupdate import install_program  # noqa: E402
from fleethub.services.zapret import WINWS_NAMES  # noqa: E402

APP = ROOT.parent / "App"
RELEASE = ROOT.parent / "Release"
BUILD = ROOT / "build"
DIST = BUILD / "dist" / "FLEETHUB"
ZIP_NAME = f"FLEETHUB-{APP_VERSION}-win64.zip"
# Та же сборка под постоянным именем: на неё ведёт кнопка «Скачать» в README
# (github.com/<repo>/releases/latest/download/FLEETHUB-win64.zip всегда отдаёт последнюю версию)
STABLE_ZIP_NAME = "FLEETHUB-win64.zip"
LEGACY_ZIP_NAME = f"FX_HUB-{APP_VERSION}-win64.zip"
LEGACY_STABLE_ZIP_NAME = "FX_HUB-win64.zip"   # постоянная ссылка из старых версий README

# Лишнее для окна на виджетах: программный OpenGL, переводы Qt, ненужные форматы картинок
QT_TRIM = ["opengl32sw.dll", "translations", "plugins/platforms/qdirect2d.dll",
           *[f"plugins/imageformats/q{f}.dll" for f in ("jpeg", "webp", "tiff", "icns", "wbmp", "tga", "pdf", "gif")]]

# Личное и временное — в архив для раздачи не попадает
PRIVATE_IN_ZAPRET = ["_fleethub_run.bat", "_fxhub_run.bat", "lists/list-general-user.txt", "lists/list-exclude-user.txt",
                     "lists/ipset-exclude-user.txt", "utils/game_filter.enabled", "utils/youtube_ws.enabled"]


def step(text: str) -> None:
    print(f"\n=== {text}", flush=True)


def app_running() -> bool:
    names = {"fleethub.exe", "fx_hub.exe"}
    return any((p.info["name"] or "").lower() in names for p in psutil.process_iter(["name"]))


BUNDLE = BUILD / "bundle" / "runtime"


def prepare_bundle() -> None:
    """Стартовый набор, который вшивается в программу: стратегии Flowseal и TG WS Proxy
    из рабочей папки App\\data (или data проекта), без личных и временных файлов."""
    step("Стартовый набор (стратегии и прокси)")
    source = next((d for d in (APP / "data", ROOT / "data")
                   if any((d / "zapret" / "bin" / name).exists() for name in WINWS_NAMES)
                   and (d / "tg-ws-proxy" / "proxy").exists()), None)
    if not source:
        raise SystemExit("Нет готовых стратегий и прокси ни в App\\data, ни в data проекта — "
                         "запустите FLEETHUB один раз, чтобы он их скачал.")
    shutil.rmtree(BUNDLE, ignore_errors=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.part")
    shutil.copytree(source / "zapret", BUNDLE / "zapret", ignore=ignore)
    shutil.copytree(source / "tg-ws-proxy", BUNDLE / "tg-ws-proxy", ignore=ignore)
    for rel in PRIVATE_IN_ZAPRET + ["utils/check_updates.enabled"]:
        (BUNDLE / "zapret" / rel).unlink(missing_ok=True)
    from fleethub.services.tgproxy import read_version as tg_version
    from fleethub.services.zapret import read_version as zapret_version
    print(f"  Flowseal {zapret_version(BUNDLE / 'zapret')}, TG WS Proxy {tg_version(BUNDLE / 'tg-ws-proxy')} "
          f"(из {source})")


def build() -> None:
    prepare_bundle()
    step(f"Значок")
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_icon.py")], check=True)

    step(f"PyInstaller — FLEETHUB {APP_VERSION}")
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
        "--name", "FLEETHUB", "--windowed", "--uac-admin",
        "--icon", str(ROOT / "assets" / "app.ico"),
        "--add-data", f"{ROOT / 'assets'};assets",
        "--add-data", f"{BUNDLE};runtime",
        "--paths", str(ROOT),
        "--hidden-import", "fleethub._bundle_deps",
        # httpx/h2 нужны TG WS Proxy с 1.11.0; часть их модулей грузится динамически
        *[a for m in ("httpx", "httpcore", "h2", "hpack", "hyperframe", "h11", "anyio", "sniffio", "idna")
          for a in ("--collect-submodules", m)],
        "--exclude-module", "tkinter",
        "--exclude-module", "PySide6.QtQml", "--exclude-module", "PySide6.QtQuick",
        "--exclude-module", "PySide6.QtOpenGL", "--exclude-module", "PySide6.QtPdf",
        "--exclude-module", "PySide6.QtDBus",
        "--distpath", str(BUILD / "dist"), "--workpath", str(BUILD / "work"), "--specpath", str(BUILD),
        str(ROOT / "FLEETHUB.pyw"),
    ]
    subprocess.run(cmd, check=True, cwd=ROOT)
    qt = DIST / "_internal" / "PySide6"
    for rel in QT_TRIM:
        p = qt / rel
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)


def size_mb(folder: Path) -> float:
    return sum(f.stat().st_size for f in folder.rglob("*") if f.is_file()) / 1e6


def copy_to_app() -> None:
    step(f"Обновляю {APP}")
    install_program(DIST, APP)
    (APP / "FX_HUB.exe").unlink(missing_ok=True)
    print(f"\nГотово: {APP / 'FLEETHUB.exe'}")


def changelog_notes(version: str) -> str:
    """Текст раздела «## <версия>» из CHANGELOG.md."""
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    m = re.search(rf"^## {re.escape(version)}\s*$(.*?)(?=^## |\Z)", text, flags=re.M | re.S)
    if not m or not m.group(1).strip():
        raise SystemExit(f"В CHANGELOG.md нет раздела «## {version}» — опишите, что нового в этой версии.")
    return m.group(1).strip()


def make_release() -> Path:
    """Архив для раздачи + latest.json для обновлялки + текст релиза для GitHub."""
    step("Версия для раздачи")
    notes = changelog_notes(APP_VERSION)
    # Папки data в архиве нет: стратегии и прокси вшиты в программу и развернутся при первом
    # запуске, а личного (настройки, ключи, списки) в архив так не попасть физически.
    stage = BUILD / "release" / "FLEETHUB"
    shutil.rmtree(stage.parent, ignore_errors=True)
    install_program(DIST, stage)
    shutil.copytree(ROOT / "assets" / "licenses", stage / "licenses")
    shutil.copy2(ROOT / "LICENSE", stage / "licenses" / "FLEETHUB.txt")
    shutil.copy2(ROOT / "tools" / "release_readme.txt", stage / "Прочитай меня.txt")
    # Старые обновлялки запускают из архива FX_HUB.exe; новая установка удалит его из папки пользователя.
    shutil.copy2(stage / "FLEETHUB.exe", stage / "FX_HUB.exe")

    RELEASE.mkdir(exist_ok=True)
    for pattern in ("FLEETHUB-*-win64.zip", "FX_HUB-*-win64.zip"):
        for old in RELEASE.glob(pattern):
            old.unlink()
    out = RELEASE / ZIP_NAME
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for f in sorted(stage.rglob("*")):
            if f.is_file():
                z.write(f, f.relative_to(stage.parent))

    shutil.copy2(out, RELEASE / STABLE_ZIP_NAME)
    shutil.copy2(out, RELEASE / LEGACY_ZIP_NAME)
    shutil.copy2(out, RELEASE / LEGACY_STABLE_ZIP_NAME)
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    manifest = {
        "version": APP_VERSION,
        "url": f"https://github.com/{UPDATE_REPO}/releases/download/v{APP_VERSION}/{ZIP_NAME}",
        "file": ZIP_NAME,
        "size": out.stat().st_size,
        "sha256": digest,
        "date": time.strftime("%Y-%m-%d"),
        "notes": notes,
    }
    (RELEASE / "latest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (RELEASE / "notes.md").write_text(notes + "\n", encoding="utf-8")
    print(f"\nГотово ({APP_VERSION}):")
    print(f"  {out}  ({out.stat().st_size / 1e6:.0f} МБ, распакованный {size_mb(stage):.0f} МБ)")
    print(f"  {RELEASE / 'latest.json'}")
    print("Выложить на GitHub:  publish.bat")
    return out


def main() -> int:
    args = sys.argv[1:]
    if "--no-build" not in args and "--copy" not in args:
        build()
    if "--release" in args:
        make_release()
    if "--app" in args or "--copy" in args:
        if app_running():
            print("\nСборка готова, но FLEETHUB сейчас запущен. Закройте его (значок в трее → Выход)\n"
                  "и запустите:  build.bat --app --no-build")
            return 2
        copy_to_app()
    if not {"--release", "--app", "--copy"} & set(args):
        print(f"\nСобрано: {DIST / 'FLEETHUB.exe'}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except subprocess.CalledProcessError as e:
        print(f"\nСборка не удалась: {e}")
        sys.exit(1)
