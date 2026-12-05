"""Одноразовый импорт настроек из старого Zapret Hub (%LOCALAPPDATA%\\Zapret_Hub).

Переносится: ключ и порт Telegram-прокси (чтобы Telegram не пришлось
перенастраивать), выбранная стратегия, режимы Game Filter и IPSet, свои списки.
"""
from __future__ import annotations

import re
import shutil

from fleethub import paths
from fleethub.config import read_json
from fleethub.log import log

LIST_FILES = ("list-general-user.txt", "list-exclude-user.txt", "ipset-exclude-user.txt")


def old_hub_exists() -> bool:
    return (paths.OLD_HUB_DATA / "data" / "settings.json").exists()


def import_old_hub(settings) -> list[str]:
    old = read_json(paths.OLD_HUB_DATA / "data" / "settings.json", {})
    if not old:
        return []
    done: list[str] = []
    secret = str(old.get("tg_proxy_secret") or "")
    if re.fullmatch(r"[0-9a-fA-F]{32}", secret):
        settings.set("tg_secret", secret.lower(), save=False)
        settings.set("tg_host", old.get("tg_proxy_host") or "127.0.0.1", save=False)
        settings.set("tg_port", int(old.get("tg_proxy_port") or 1443), save=False)
        dc = [d.strip() for d in str(old.get("tg_proxy_dc_ip") or "").split(",") if d.strip()]
        if dc:
            settings.set("tg_dc_ip", dc, save=False)
        settings.set("tg_cfproxy", bool(old.get("tg_proxy_cfproxy_enabled", True)), save=False)
        settings.set("tg_fake_tls_domain", old.get("tg_proxy_fake_tls_domain") or "", save=False)
        if "tg-ws-proxy" in (old.get("enabled_component_ids") or []):
            settings.set("tg_enabled", True, save=False)
        done.append("ключ Telegram-прокси")
    strategy = str(old.get("selected_zapret_general") or "").split("|")[-1]
    if strategy.lower().endswith(".bat"):
        settings.set("zapret_strategy", strategy, save=False)
        done.append(f"стратегия {strategy}")
    game = {"tcpudp": "all", "tcp": "tcp", "udp": "udp"}.get(str(old.get("zapret_game_filter_mode")), "off")
    settings.set("zapret_game_filter", game, save=False)
    if old.get("zapret_ipset_mode") in ("loaded", "none", "any"):
        settings.set("zapret_ipset_mode", old["zapret_ipset_mode"], save=False)
    paths.LISTS.mkdir(parents=True, exist_ok=True)
    copied = 0
    for name in LIST_FILES:
        src = paths.OLD_HUB_DATA / "configs" / name
        dst = paths.LISTS / name
        if src.exists() and src.stat().st_size and not dst.exists():
            shutil.copyfile(src, dst)
            copied += 1
    if copied:
        done.append("свои списки")
    settings.set("migrated_from_old_hub", True, save=False)
    settings.save()
    log.info("Импорт из Zapret Hub: %s", ", ".join(done) or "нечего переносить")
    return done
