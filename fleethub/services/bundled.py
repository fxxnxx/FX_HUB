"""Стартовый набор: стратегии Flowseal и TG WS Proxy, вшитые в программу.

Это только запасной вариант, а не источник обновлений. Сами компоненты обновляются
напрямую с GitHub их авторов (Flowseal), независимо от обновлений FLEETHUB.

Вшитая копия используется:
  • при первом запуске и если программу перенесли без папки data — разворачивается целиком;
  • если в data не хватает файлов той же версии (например, их удалил антивирус);
  • если вместе с новой версией FLEETHUB пришла более новая сборка — ставится она.
Более новую версию в data вшитая копия никогда не заменяет старой.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from fleethub import net, paths
from fleethub.log import log
from fleethub.services.tgproxy import TgProxyService, read_version as tg_version
from fleethub.services.zapret import ZapretService, read_version as zapret_version

NAMES = {"zapret": "zapret", "tg": "tg-ws-proxy"}


def _fill_missing(src: Path, dst: Path) -> int:
    """Докопировать отсутствующие файлы, ничего не перезаписывая."""
    copied = 0
    for f in src.rglob("*"):
        target = dst / f.relative_to(src)
        if f.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
            copied += 1
    return copied


def _ensure(key: str, svc, read_version) -> str:
    src = paths.BUNDLED / NAMES[key]
    if not src.exists():
        return ""
    bundled, installed = read_version(src), read_version(svc.dir)
    if not svc.is_installed():
        # Файлы другой (более новой) версии не смешиваем со старыми — это решит «Восстановить»
        if installed and bundled and installed != bundled:
            return "missing"
        count = _fill_missing(src, svc.dir)
        log.info("Стартовый набор: %s развёрнут (%s файлов)", NAMES[key], count)
        return "restored"
    if bundled and installed and net.version_key(bundled) > net.version_key(installed):
        svc.install_from_folder(src)
        log.info("Стартовый набор: %s обновлён %s → %s", NAMES[key], installed, bundled)
        return "updated"
    return ""


def ensure_components(zapret: ZapretService, tg: TgProxyService) -> dict[str, str]:
    done = {}
    for key, svc, reader in (("zapret", zapret, zapret_version), ("tg", tg, tg_version)):
        try:
            done[key] = _ensure(key, svc, reader)
        except OSError as e:
            log.warning("Стартовый набор %s: %s", key, e)
    (zapret.dir / "utils" / "check_updates.enabled").unlink(missing_ok=True)
    return done


def install_bundled(key: str, svc) -> str:
    """Поставить вшитую копию целиком (запасной вариант, когда нет интернета)."""
    src = paths.BUNDLED / NAMES[key]
    if not src.exists():
        raise FileNotFoundError("В программе нет копии компонентов")
    return svc.install_from_folder(src)
