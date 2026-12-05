"""Где что лежит.

Программа портативная: все данные хранятся в папке data рядом с программой
(или там, куда указывает FLEETHUB_DATA; старая FX_HUB_DATA поддерживается).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))

if FROZEN:
    # Собранный exe: папка с FLEETHUB.exe
    APP_ROOT = Path(sys.executable).resolve().parent
    ASSETS = Path(getattr(sys, "_MEIPASS", APP_ROOT)) / "assets"
    # Стратегии Flowseal и TG WS Proxy, вшитые в программу (разворачиваются в data)
    BUNDLED = Path(getattr(sys, "_MEIPASS", APP_ROOT)) / "runtime"
else:
    # Запуск из исходников: корень проекта (папка над fleethub)
    APP_ROOT = Path(__file__).resolve().parent.parent
    ASSETS = APP_ROOT / "assets"
    BUNDLED = APP_ROOT / "build" / "bundle" / "runtime"   # готовится при сборке

DATA = Path(os.environ.get("FLEETHUB_DATA") or os.environ.get("FX_HUB_DATA") or (APP_ROOT / "data"))
# Путь к стратегиям держим коротким: у cmd.exe предел длины команды 8191 символ,
# а в длинных стратегиях Flowseal путь подставляется ~50 раз.
ZAPRET_DIR = DATA / "zapret"
TGPROXY_DIR = DATA / "tg-ws-proxy"
WARLINK_DIR = DATA / "warlink"          # WarLink.exe и его папка warlink_core
LISTS = DATA / "lists"
LOGS = DATA / "logs"
BACKUPS = DATA / "backups"
CACHE = DATA / "cache"

SETTINGS_FILE = DATA / "settings.json"
DNS_PROFILES_FILE = DATA / "dns_profiles.json"
DNS_BACKUP_FILE = DATA / "dns_backup.json"

APP_LOG = LOGS / "fleethub.log"
ZAPRET_LOG = LOGS / "zapret.log"
TGPROXY_LOG = LOGS / "tgproxy.log"

# Данные старого Zapret Hub (для одноразового импорта настроек)
OLD_HUB_DATA = Path(os.environ.get("LOCALAPPDATA", "")) / "Zapret_Hub"


def ensure_dirs() -> None:
    for p in (DATA, LISTS, LOGS, BACKUPS, CACHE):
        p.mkdir(parents=True, exist_ok=True)
