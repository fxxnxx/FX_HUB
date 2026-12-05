"""Настройки программы: data/settings.json."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

from fleethub import paths

DEFAULTS: dict[str, Any] = {
    # --- zapret (Flowseal) ---
    "zapret_strategy": "general.bat",
    "zapret_favorites": [],
    "zapret_game_filter": "off",        # off | all | tcp | udp
    "zapret_game_tcp_range": "",        # пусто = 1024-65535
    "zapret_game_udp_range": "",
    "zapret_ipset_mode": "none",        # loaded | none | any (как у Flowseal)
    "zapret_test_results": {},          # {strategy: {"ok": n, "total": n, "ts": ...}}
    # --- TG WS Proxy ---
    "tg_enabled": False,                # использовать прокси: запускается вместе с обходом
    "tg_host": "127.0.0.1",
    "tg_port": 1443,
    "tg_secret": "",
    "tg_dc_ip": ["2:149.154.167.220", "4:149.154.167.220"],
    "tg_cfproxy": True,
    "tg_fake_tls_domain": "",
    "tg_buf_kb": 256,
    "tg_pool_size": 4,
    # --- DNS ---
    "dns_xbox_autoupdate": True,        # сверять адреса Xbox DNS с сайтом (запуск + каждые 6 ч)
    "dns_watch": True,                  # раз в 5 минут проверять выбранный DNS и сообщать, если он не отвечает
    "dns_builtin_seen": None,           # какие встроенные профили уже добавлялись (None — файл из версий до 1.2.0)
    # --- сервисы через hosts (список GeoHideDNS) ---
    "geohosts_enabled": False,
    "geohosts_services": [],            # названия разделов списка, которые человек выбрал
    "geohosts_checked": 0,              # когда последний раз скачивали список
    # --- WarLink ---
    "warlink_resume_zapret": False,     # обход на паузе, пока открыт WarLink: включить, когда он закроется
    # --- запуск ---
    "autostart_windows": False,
    "start_minimized": False,
    "close_to_tray": True,
    "launch_zapret": False,
    "launch_tg": False,
    "autopick_on_start": True,          # при запуске проверить стратегию; если плохая — подобрать
    "check_updates_on_start": True,
    "components_autoupdate": False,     # ставить новые версии Flowseal и TG WS Proxy сами (по умолчанию — вручную)
    "components_skip": {},              # версии, от которых откатились или которые не подошли, — не предлагать
    # --- вид ---
    "accent": "signal",
    "new_year_effects": True,           # падающий снег поверх окна
    # --- служебное ---
    "migrated_from_old_hub": False,
    "tray_hint_shown": False,
}


class Settings:
    def __init__(self, path: Path = paths.SETTINGS_FILE):
        self.path = path
        self._lock = threading.RLock()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.is_new = not path.exists()
        self.load()
        if not self._data.get("tg_secret"):
            self._data["tg_secret"] = os.urandom(16).hex()
            self.save()

    def load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    stored = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(stored, dict):
                        # раньше прокси запускался отдельной настройкой «launch_tg»
                        if "tg_enabled" not in stored and stored.get("launch_tg"):
                            stored["tg_enabled"] = True
                        self._data.update(stored)
                except (OSError, ValueError):
                    pass

    def save(self) -> None:
        with self._lock:
            write_json(self.path, self._data)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if key in self._data:
                return copy.deepcopy(self._data[key])
            return copy.deepcopy(DEFAULTS.get(key, default))

    def set(self, key: str, value: Any, save: bool = True) -> None:
        with self._lock:
            self._data[key] = value
            if save:
                self.save()

    def update(self, values: dict[str, Any]) -> None:
        with self._lock:
            self._data.update(values)
            self.save()


def write_json(path: Path, data: Any) -> None:
    """Атомарная запись: сначала во временный файл, потом замена."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
