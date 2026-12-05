"""Выложить версию на GitHub (после build.bat --release).

Если установлена утилита GitHub CLI (gh) и выполнен вход (gh auth login) — релиз
создаётся автоматически. Иначе открывается страница нового релиза на GitHub
с уже заполненными номером и описанием, и папка Release — останется перетащить
пять файлов в окно браузера и нажать «Publish release».
"""
import json
import shutil
import subprocess
import sys
import urllib.parse
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from fleethub import APP_VERSION, UPDATE_REPO  # noqa: E402

RELEASE = ROOT.parent / "Release"
ZIP = RELEASE / f"FLEETHUB-{APP_VERSION}-win64.zip"
STABLE_ZIP = RELEASE / "FLEETHUB-win64.zip"     # копия под постоянным именем для кнопки в README
LEGACY_ZIP = RELEASE / f"FX_HUB-{APP_VERSION}-win64.zip"  # шаблон URL обновлялки FX HUB 1.2.0
LEGACY_STABLE_ZIP = RELEASE / "FX_HUB-win64.zip"  # совместимость со старыми ссылками
MANIFEST = RELEASE / "latest.json"
NOTES = RELEASE / "notes.md"
TAG = f"v{APP_VERSION}"
TITLE = f"FLEETHUB {APP_VERSION}"


def main() -> int:
    for f in (ZIP, STABLE_ZIP, LEGACY_ZIP, LEGACY_STABLE_ZIP, MANIFEST, NOTES):
        if not f.exists():
            print(f"Нет {f.name} — сначала выполните  build.bat --release")
            return 1
    if json.loads(MANIFEST.read_text(encoding="utf-8")).get("version") != APP_VERSION:
        print("latest.json от другой версии — выполните  build.bat --release  ещё раз")
        return 1

    gh = shutil.which("gh") or next((str(p) for p in (Path(r"C:\Program Files\GitHub CLI\gh.exe"),) if p.exists()), None)
    if gh and subprocess.run([gh, "auth", "status"], capture_output=True).returncode == 0:
        print(f"Создаю релиз {TAG} в {UPDATE_REPO}…")
        res = subprocess.run([gh, "release", "create", TAG, str(ZIP), str(STABLE_ZIP), str(LEGACY_ZIP),
                              str(LEGACY_STABLE_ZIP), str(MANIFEST), "--repo", UPDATE_REPO,
                              "--title", TITLE, "--notes-file", str(NOTES)])
        if res.returncode == 0:
            print(f"\nГотово: https://github.com/{UPDATE_REPO}/releases/tag/{TAG}")
            print("Программа у людей увидит обновление при следующей проверке (запуск или раз в 6 часов).")
            return 0
        print("\ngh не смог создать релиз — выкладываем вручную.\n")

    notes = NOTES.read_text(encoding="utf-8")
    query = urllib.parse.urlencode({"tag": TAG, "title": TITLE, "body": notes})
    url = f"https://github.com/{UPDATE_REPO}/releases/new?{query}"
    print(f"Открываю страницу нового релиза {TAG}. Дальше:")
    print(f"  1. Перетащите в поле «Attach binaries» пять файлов из открывшейся папки:")
    print(f"       {ZIP.name}")
    print(f"       {STABLE_ZIP.name}")
    print(f"       {LEGACY_ZIP.name}")
    print(f"       {LEGACY_STABLE_ZIP.name}")
    print(f"       {MANIFEST.name}")
    print(f"  2. Нажмите «Publish release».")
    print("Всё: программа у людей увидит обновление при следующей проверке.")
    webbrowser.open(url)
    subprocess.run(["explorer", "/select,", str(ZIP)])
    return 0


if __name__ == "__main__":
    sys.exit(main())
