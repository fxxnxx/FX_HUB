"""Сервисы через hosts: список GeoHideDNS.

GeoHideDNS (github.com/Internet-Helper/GeoHideDNS) регулярно выкладывает файл hosts:
для ~100 сервисов (ChatGPT, Claude, Gemini, Spotify…) — адреса своих прокси, через
которые эти сайты видят не российский IP. Человек выбирает нужные сервисы, FLEETHUB
пишет их строки в hosts между своими метками и раз в 6 часов сверяет со свежим списком.

Почему hosts: Windows смотрит в него раньше, чем спрашивает DNS. Провайдеру нечего
подменять и нечего блокировать, а системный DNS и остальной интернет не трогаются.
Шифрование сайтов остаётся сквозным: прокси видит только имя сайта, как и DNS-сервис.
"""
from __future__ import annotations

import ipaddress
import re
import time
import urllib.error
from dataclasses import dataclass, field
from pathlib import Path

from fleethub import net, paths, system
from fleethub.log import log

SOURCE_URL = "https://raw.githubusercontent.com/Internet-Helper/GeoHideDNS/refs/heads/main/hosts/hosts"
PROJECT_URL = "https://github.com/Internet-Helper/GeoHideDNS"
BEGIN = "# FLEETHUB: GeoHideDNS (begin). Managed by FLEETHUB, do not edit"
END = "# FLEETHUB: GeoHideDNS (end)"
LEGACY_BEGIN = "# FX_HUB: GeoHideDNS (begin). Managed by FX HUB, do not edit"
LEGACY_END = "# FX_HUB: GeoHideDNS (end)"
LEGACY_MARKERS = (LEGACY_BEGIN, LEGACY_END)
CACHE_FILE = paths.DATA / "geohosts.txt"      # последняя скачанная версия списка
ICONS_DIR = paths.CACHE / "icons"             # логотипы сервисов: качаются один раз
# Откуда брать логотип сайта: значки Google (64×64), а если не ответит — Яндекса
ICON_SOURCES = ("https://www.google.com/s2/favicons?domain={host}&sz=64",
                "https://favicon.yandex.net/favicon/v2/{host}?size=120")
SKIP_SECTIONS = {"Работающие IP без прокси"}  # служебный раздел: localhost, форум, тест самого GeoHide
MIN_SECTIONS = 10                             # меньше — значит, скачалось что-то не то

_DOMAIN = re.compile(r"^(?=.{1,253}$)(?:[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")


class GeoHostsError(Exception):
    pass


@dataclass
class Section:
    name: str
    entries: list[tuple[str, str]] = field(default_factory=list)   # (адрес, домен)

    @property
    def is_ai(self) -> bool:
        return self.name.endswith(" AI") or "Copilot" in self.name

    @property
    def title(self) -> str:
        """Название без хвоста « AI»: в окне нейросети и так в своей группе."""
        return self.name[:-3] if self.name.endswith(" AI") else self.name

    @property
    def domains(self) -> int:
        return len({d for _, d in self.entries})

    @property
    def icon_host(self) -> str | None:
        """Сайт, чей логотип показать. Из доменов раздела берём тот, где больше слов из названия,
        а при равенстве — главный (меньше уровней, .com): Claude → claude.ai, а не api.claude.ai;
        Google Gemini → gemini.google.com. Ни одного совпадения — без логотипа, чтобы у сборных
        разделов вроде «Остальное» не оказалось чужой картинки."""
        words = [w for w in re.findall(r"[a-z0-9]+", self.title.lower()) if len(w) >= 3]
        best, best_key = None, None
        for _, domain in self.entries:
            host = domain.removeprefix("www.")
            hits = [i for i, w in enumerate(words) if w in host]
            if not hits:
                continue
            key = (-len(hits), hits[0], host.count("."), not host.endswith(".com"), len(host))
            if best_key is None or key < best_key:
                best, best_key = host, key
        return best


def _usable_ip(value: str) -> bool:
    """Только настоящие внешние адреса: строки, ведущие в никуда или на этот ПК, не берём."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return ip.is_global


def parse(text: str) -> tuple[str, list[Section]]:
    """Разобрать список: (дата обновления из шапки, разделы по порядку).
    Раздел — строка-комментарий «# Название», за которой идут строки «адрес домен»."""
    updated = ""
    sections: list[Section] = []
    comment = ""
    current: Section | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("###"):
            continue
        if line.startswith("#"):
            comment = line.lstrip("#").strip()
            if comment.lower().startswith("последнее обновление:"):
                updated = comment.split(":", 1)[1].strip()
            continue
        if current is None or current.name != comment:
            current = Section(comment)
            sections.append(current)
        parts = line.split("#", 1)[0].split()
        if len(parts) < 2 or not _usable_ip(parts[0]):
            continue
        for name in parts[1:]:
            name = name.lower().rstrip(".")
            if _DOMAIN.match(name):
                current.entries.append((parts[0], name))
    merged: dict[str, Section] = {}
    for sec in sections:          # один раздел может встретиться дважды — склеиваем
        if sec.name and sec.name not in SKIP_SECTIONS and sec.entries:
            merged.setdefault(sec.name, Section(sec.name)).entries.extend(sec.entries)
    return updated, list(merged.values())


def icon_path(host: str) -> Path:
    return ICONS_DIR / f"{host}.png"


def fetch_icon(host: str) -> Path | None:
    """Скачать логотип сайта в кэш (если ещё нет). None — логотипа не нашлось."""
    path = icon_path(host)
    if path.exists():
        return path if path.stat().st_size else None
    answered = False
    # Сначала сам адрес, потом основной сайт: у gql.twitch.tv значка нет, а у twitch.tv есть
    parent = ".".join(host.split(".")[-2:])
    for template in [t.format(host=h) for h in dict.fromkeys((host, parent)) for t in ICON_SOURCES]:
        try:
            dest = net.download(template, path, timeout=10)
        except urllib.error.HTTPError:    # сервис ответил «значка нет» (у Google — 404)
            answered = True
            continue
        except OSError:                   # нет сети — попробуем в другой раз
            continue
        answered = True
        if dest.stat().st_size > 100:     # у Яндекса «значка нет» — пустая картинка в 70 байт
            return dest
    if answered:
        ICONS_DIR.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")             # пустой файл: «не нашлось», больше не спрашивать
    else:
        path.unlink(missing_ok=True)
    return None


class GeoHostsService:
    def __init__(self, settings):
        self.settings = settings

    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("geohosts_enabled"))

    @property
    def selected(self) -> list[str]:
        return list(self.settings.get("geohosts_services") or [])

    def cached(self) -> tuple[str, list[Section]]:
        """Последний скачанный список (без сети). Пусто — ещё не скачивали."""
        try:
            return parse(CACHE_FILE.read_text(encoding="utf-8"))
        except OSError:
            return "", []

    def download(self) -> tuple[str, bool]:
        """Скачать свежий список. Возвращает (дата обновления, изменился ли он).
        Битый или подозрительно короткий список не сохраняем — остаётся прошлый."""
        try:
            text = net.get_text(SOURCE_URL, timeout=30)
        except OSError as e:
            raise GeoHostsError(f"Не удалось скачать список GeoHideDNS: {e}") from e
        updated, sections = parse(text)
        if len(sections) < MIN_SECTIONS:
            raise GeoHostsError("Список GeoHideDNS скачался не целиком — оставил прошлый")
        self.settings.set("geohosts_checked", time.time())
        old = CACHE_FILE.read_text(encoding="utf-8") if CACHE_FILE.exists() else ""
        if text == old:
            return updated, False
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(text, encoding="utf-8")
        log.info("GeoHideDNS: новый список от %s (%d разделов)", updated or "?", len(sections))
        return updated, True

    def lines(self) -> list[str]:
        """Строки hosts для выбранных сервисов из последнего списка."""
        chosen = set(self.selected)
        out = []
        for sec in self.cached()[1]:
            if sec.name in chosen:
                out.append(f"# {sec.name}")
                out += [f"{ip} {domain}" for ip, domain in sec.entries]
        return out

    def apply(self) -> int:
        """Привести hosts в соответствие с выбором. Возвращает число записей."""
        lines = self.lines() if self.enabled else []
        system.hosts_set_block(LEGACY_BEGIN, LEGACY_END, [])
        system.hosts_set_block(BEGIN, END, lines)
        log.info("GeoHideDNS: в hosts %d записей (%s)", sum(not ln.startswith("#") for ln in lines),
                 ", ".join(self.selected) if lines else "выключено")
        return sum(not ln.startswith("#") for ln in lines)

    def update(self, force: bool = False) -> tuple[str, bool]:
        """Скачать список, если пора (или force), и переписать hosts, если что-то поменялось."""
        due = force or time.time() - float(self.settings.get("geohosts_checked") or 0) > 6 * 3600 \
            or not CACHE_FILE.exists()
        updated, changed = self.download() if due else (self.cached()[0], False)
        if self.enabled and (changed or not self.in_hosts()):
            self.apply()
        return updated, changed

    @staticmethod
    def in_hosts() -> bool:
        text = system.hosts_read()
        return BEGIN in text or LEGACY_BEGIN in text

    @staticmethod
    def remove() -> None:
        system.hosts_set_block(LEGACY_BEGIN, LEGACY_END, [])
        system.hosts_set_block(BEGIN, END, [])


def stats() -> tuple[int, int]:
    return system.hosts_stats(BEGIN, END, LEGACY_MARKERS)
