"""DNS: профили серверов, применение к сетевым адаптерам, проверка «живости».

Профили хранятся в data/dns_profiles.json — их можно добавлять и править из
интерфейса (например, когда Xbox DNS пишет в Telegram новые адреса).

- У профиля может быть шаблон DoH (DNS over HTTPS). Тогда Windows 11 шифрует
  запросы к этим серверам, и провайдер не может их подменить. Некоторые сервисы
  (DNS-AI) на обычные запросы вообще не отвечают — только через DoH.
- Ставятся только адреса, которые отвечают с этого компьютера. Нет в сети IPv6 —
  IPv6-адреса не прописываются. Если провайдер режет DoH, а обычные запросы проходят,
  адреса ставятся без шифрования (с предупреждением).
- «Проверка нейросетей»: FLEETHUB спрашивает профиль про chatgpt.com и claude.ai и
  сравнивает с настоящими адресами. Так видно, открывает ли DNS нейросети на самом деле:
  сервис может быть выключен (отдаёт 0.0.0.0), а провайдер — подменять обычные запросы.
- Перед первым изменением DNS сохраняются исходные настройки (data/dns_backup.json),
  чтобы кнопка «Вернуть как было» могла их восстановить.
"""
from __future__ import annotations

import base64
import ipaddress
import json
import random
import re
import socket
import ssl
import struct
import sys
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import certifi

from fleethub import net, paths, system
from fleethub.config import read_json, write_json
from fleethub.log import log

XBOX_SITE = "https://xbox-dns.ru/"
XBOX_CHANNEL = "https://t.me/+YOhR4ooZYN02Njgy"
FALLBACK_RESOLVERS = ("1.1.1.1", "8.8.8.8", "77.88.8.8")

# Сервисы, которые сейчас не работают: у них в списке плашка «Временно недоступен»
# и кнопка на объявление. Когда сервис вернётся — убрать запись.
OUTAGES = {"xbox": "https://t.me/xbox_dns/192"}

# DoH встроен в Windows 11 (сборка 22000 и новее). В Windows 10 адреса ставятся без шифрования.
DOH_SUPPORTED = sys.platform == "win32" and sys.getwindowsversion().build >= 22000
# Здесь Windows хранит, к каким DNS-серверам адаптера ходить через DoH (так же делает окно «Параметры»)
DOH_KEY = r"HKLM:\SYSTEM\CurrentControlSet\Services\Dnscache\InterfaceSpecificParameters"

DEFAULT_PROFILES = [
    {
        "id": "xbox", "name": "Xbox DNS",
        "ipv4": ["111.88.96.54", "111.88.96.55"],
        "ipv6": ["2a00:ab00:1233:26::50", "2a00:ab00:1233:26::51"],
        "doh": "https://xbox-dns.ru/dns-query",
        "note": "Нейросети, игры и сервисы без VPN · xbox-dns.ru",
        "site": XBOX_SITE,
    },
    {
        "id": "comss", "name": "Comss DNS",
        "ipv4": ["83.220.169.155", "212.109.195.93"],
        "ipv6": [],
        "doh": "https://dns.comss.one/dns-query",
        "note": "Нейросети и сервисы без VPN, как Xbox DNS. Режет рекламу · comss.one",
        "site": "https://www.comss.ru/page.php?id=7315",
    },
    {
        "id": "dnsai", "name": "DNS-AI",
        "ipv4": ["194.87.196.13", "186.246.49.127"],
        "ipv6": ["2a00:b700:5::3:62", "2a0a:2b41:0:500d::53"],
        "doh": "https://dns.dns-ai.ru/dns-query",
        "note": "Нейросети без VPN, режет рекламу и телеметрию. Работает только через DoH · dns-ai.ru",
        "site": "https://dns-ai.ru/#setup",
    },
    {
        "id": "cloudflare", "name": "Cloudflare",
        "ipv4": ["1.1.1.1", "1.0.0.1"],
        "ipv6": ["2606:4700:4700::1111", "2606:4700:4700::1001"],
        "doh": "https://cloudflare-dns.com/dns-query",
        "note": "Быстрый публичный DNS",
    },
    {
        "id": "google", "name": "Google",
        "ipv4": ["8.8.8.8", "8.8.4.4"],
        "ipv6": ["2001:4860:4860::8888", "2001:4860:4860::8844"],
        "doh": "https://dns.google/dns-query",
        "note": "Публичный DNS Google",
    },
]
FIRST_BUILTINS = ("xbox", "cloudflare", "google")   # встроенные профили версий до 1.2.0

# Проверка нейросетей: у этих сайтов настоящие адреса одинаковы почти из любого места
AI_PROBES = ("chatgpt.com", "claude.ai")
# Откуда берём настоящие адреса: DoH Cloudflare и Google, а если DoH режут — обычный запрос
AI_REFERENCE = (("1.1.1.1", "https://cloudflare-dns.com/dns-query"), ("8.8.8.8", "https://dns.google/dns-query"),
                ("1.1.1.1", ""))


class DnsError(Exception):
    pass


@dataclass
class Adapter:
    index: int
    alias: str
    description: str
    guid: str
    ipv4: list[str] = field(default_factory=list)
    ipv6: list[str] = field(default_factory=list)
    manual4: list[str] = field(default_factory=list)
    manual6: list[str] = field(default_factory=list)
    v4net: bool = True        # есть выход в интернет по IPv4 (маршрут по умолчанию)
    v6net: bool = False       # есть настоящий IPv6: глобальный адрес и маршрут по умолчанию
    doh: bool = False         # для DNS этого адаптера включено шифрование DoH

    @property
    def is_manual(self) -> bool:
        return bool(self.manual4 or self.manual6)


def _split(value) -> list[str]:
    """Список адресов из строки реестра или JSON. Старый Zapret Hub оставлял
    в реестре нулевые символы после адресов — их отбрасываем."""
    if not value:
        return []
    raw = value if isinstance(value, list) else re.split(r"[,\s]+", str(value))
    out = []
    for v in raw:
        v = str(v).replace("\x00", "").strip()
        try:
            ipaddress.ip_address(v)
        except ValueError:
            continue
        out.append(v)
    return out


def valid_ip(value: str, version: int) -> bool:
    try:
        return ipaddress.ip_address(value.strip()).version == version
    except ValueError:
        return False


def valid_doh(url: str) -> bool:
    """Шаблон DoH — адрес вида https://сервер/dns-query."""
    url = url.strip()
    try:
        parts = urllib.parse.urlsplit(url)
        return parts.scheme == "https" and bool(parts.hostname) and not re.search(r"\s", url)
    except ValueError:
        return False


def doh_template(profile: dict) -> str:
    """Шаблон DoH, который реально будет включён: в Windows 10 DoH нет."""
    doh = (profile.get("doh") or "").strip()
    return doh if DOH_SUPPORTED and valid_doh(doh) else ""


def _packet(domain: str, tid: int) -> bytes:
    """DNS-запрос типа A."""
    qname = b"".join(bytes([len(p)]) + p.encode() for p in domain.split(".")) + b"\0"
    return struct.pack(">HHHHHH", tid, 0x0100, 1, 0, 0, 0) + qname + struct.pack(">HH", 1, 1)


def _parse_a(data: bytes) -> list[str]:
    """IPv4-адреса из DNS-ответа."""
    def skip_name(off: int) -> int:
        while off < len(data):
            n = data[off]
            if n == 0:
                return off + 1
            if n & 0xC0 == 0xC0:
                return off + 2
            off += 1 + n
        return off

    if len(data) < 12:
        return []
    answers = struct.unpack(">H", data[6:8])[0]
    off = skip_name(12) + 4
    ips = []
    for _ in range(answers):
        off = skip_name(off)
        if off + 10 > len(data):
            break
        rtype, _, _, rdlen = struct.unpack(">HHIH", data[off:off + 10])
        off += 10
        if rtype == 1 and rdlen == 4:
            ips.append(socket.inet_ntoa(data[off:off + 4]))
        off += rdlen
    return ips


def _net16(ip: str) -> str:
    return ".".join(ip.split(".")[:2])


def _answered(data: bytes) -> bool:
    """Сервер ответил по делу: «нашёл» или «такого имени нет». Отказ (REFUSED) и сбой не в счёт."""
    return len(data) >= 12 and bool(data[2] & 0x80) and data[3] & 0x0F in (0, 3)


_doh_tls: ssl.SSLContext | None = None


def _doh_context() -> ssl.SSLContext:
    # Отдельный контекст: httpx дописывает в него HTTP/2, а общий нужен urllib для загрузок
    global _doh_tls
    if _doh_tls is None:
        _doh_tls = ssl.create_default_context(cafile=certifi.where())
    return _doh_tls


class DnsService:
    def __init__(self, settings):
        self.settings = settings

    # ---------- профили ----------

    def profiles(self) -> list[dict]:
        data = read_json(paths.DNS_PROFILES_FILE, None)
        if not isinstance(data, list):
            data = [dict(p) for p in DEFAULT_PROFILES]
            write_json(paths.DNS_PROFILES_FILE, data)
            self.settings.set("dns_builtin_seen", [p["id"] for p in DEFAULT_PROFILES])
        elif self._migrate(data):
            write_json(paths.DNS_PROFILES_FILE, data)
        return data

    def _migrate(self, data: list[dict]) -> bool:
        """Довести старый файл профилей до текущей версии. True — если что-то поменялось.

        - Новые встроенные профили (Comss DNS, DNS-AI) добавляются один раз: если
          человек их удалит, они не вернутся. Если такой профиль уже заведён вручную
          (те же адреса), второй не добавляем, а только дописываем шаблон DoH.
        - Встроенным профилям дописываются шаблон DoH и сайт, если этих полей ещё нет.
        - Если во встроенный профиль вписали адреса другого сервиса (например, в Xbox DNS —
          адреса Comss, пока Xbox не работает), профилю возвращаются его родные адреса:
          у того сервиса теперь свой профиль.
        """
        seen = self.settings.get("dns_builtin_seen")
        first_run = seen is None
        seen = list(FIRST_BUILTINS) if seen is None else list(seen)
        defaults = {d["id"]: d for d in DEFAULT_PROFILES}
        changed = False
        for p in data:
            d = defaults.get(p.get("id"))
            if not d:
                continue
            mine = set(p.get("ipv4") or [])
            if any(mine & set(o["ipv4"]) for o in DEFAULT_PROFILES if o["id"] != d["id"]):
                p["ipv4"], p["ipv6"], p["doh"] = list(d["ipv4"]), list(d["ipv6"]), d.get("doh", "")
                changed = True
            for key in ("doh", "site"):
                if key not in p and d.get(key):
                    p[key] = d[key]
                    changed = True
        for i, d in enumerate(DEFAULT_PROFILES):
            if d["id"] in seen:
                continue
            seen.append(d["id"])
            changed = True
            twin = next((p for p in data if p.get("id") not in defaults
                         and set(p.get("ipv4") or []) & set(d["ipv4"])), None)
            if twin:
                for key in ("doh", "site"):
                    if not twin.get(key) and d.get(key):
                        twin[key] = d[key]
                if (twin.get("note") or "").strip() == d.get("doh"):   # шаблон DoH записывали в заметку
                    twin["note"] = d["note"]
                continue
            pos = len(data)   # сразу после предыдущего встроенного, чтобы порядок был как задуман
            for prev in reversed(DEFAULT_PROFILES[:i]):
                at = next((j for j, p in enumerate(data) if p.get("id") == prev["id"]), None)
                if at is not None:
                    pos = at + 1
                    break
            data.insert(pos, dict(d))
        if changed or first_run:
            self.settings.set("dns_builtin_seen", seen)
        return changed

    def save_profiles(self, profiles: list[dict]) -> None:
        write_json(paths.DNS_PROFILES_FILE, profiles)

    def upsert_profile(self, profile: dict) -> dict:
        profiles = self.profiles()
        if not profile.get("id"):
            profile["id"] = uuid.uuid4().hex[:8]
        for i, p in enumerate(profiles):
            if p["id"] == profile["id"]:
                profiles[i] = profile
                break
        else:
            profiles.append(profile)
        self.save_profiles(profiles)
        return profile

    def delete_profile(self, profile_id: str) -> None:
        self.save_profiles([p for p in self.profiles() if p["id"] != profile_id])

    def get_profile(self, profile_id: str) -> dict | None:
        return next((p for p in self.profiles() if p["id"] == profile_id), None)

    # ---------- адаптеры ----------

    def adapters(self) -> list[Adapter]:
        script = r"""
$r = @()
foreach ($a in @(Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object Status -eq 'Up')) {
  $v4 = @((Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue).ServerAddresses)
  $v6 = @((Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv6 -ErrorAction SilentlyContinue).ServerAddresses)
  $g = $a.InterfaceGuid
  $m4 = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces\$g" -Name NameServer -ErrorAction SilentlyContinue).NameServer
  $m6 = (Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters\Interfaces\$g" -Name NameServer -ErrorAction SilentlyContinue).NameServer
  $n4 = [bool](Get-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix '0.0.0.0/0' -ErrorAction SilentlyContinue)
  $g6 = @(Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv6 -ErrorAction SilentlyContinue |
          Where-Object { $_.IPAddress -notmatch '^(fe80|fc|fd)' })
  $n6 = ($g6.Count -gt 0) -and [bool](Get-NetRoute -InterfaceIndex $a.ifIndex -DestinationPrefix '::/0' -ErrorAction SilentlyContinue)
  $dk = "HKLM:\SYSTEM\CurrentControlSet\Services\Dnscache\InterfaceSpecificParameters\$g\DohInterfaceSettings"
  $doh = @(Get-ChildItem "$dk\Doh", "$dk\Doh6" -ErrorAction SilentlyContinue).Count -gt 0
  $r += [pscustomobject]@{ index=$a.ifIndex; alias=$a.Name; desc=$a.InterfaceDescription; guid=$g; ipv4=$v4; ipv6=$v6;
                           m4=[string]$m4; m6=[string]$m6; n4=$n4; n6=$n6; doh=$doh }
}
ConvertTo-Json -InputObject @($r) -Depth 4 -Compress
"""
        rc, out, err = system.powershell(script, timeout=30)
        if rc != 0:
            raise DnsError(err.strip() or "Не удалось прочитать сетевые адаптеры")
        items = json.loads(out.strip() or "[]")
        if isinstance(items, dict):
            items = [items]
        return [
            Adapter(
                index=int(i["index"]), alias=i.get("alias") or "", description=i.get("desc") or "",
                guid=i.get("guid") or "",
                ipv4=[a for a in _split(i.get("ipv4")) if valid_ip(a, 4)],
                ipv6=[a for a in _split(i.get("ipv6")) if valid_ip(a, 6) and not a.lower().startswith("fec0:")],
                manual4=_split(i.get("m4")), manual6=_split(i.get("m6")),
                v4net=bool(i.get("n4", True)), v6net=bool(i.get("n6")), doh=bool(i.get("doh")),
            )
            for i in items
        ]

    def active_profile_id(self, adapters: list[Adapter]) -> str:
        """'auto' — DNS от роутера/провайдера, id профиля, или 'custom'.
        Профиль ставится не целиком (только отвечающие адреса), поэтому подходит профиль,
        в котором есть все прописанные адреса."""
        if not adapters:
            return "auto"
        main = adapters[0]
        if not main.manual4 and not main.manual6:
            return "auto"
        current = set(main.manual4) | set(main.manual6)
        for p in self.profiles():
            if current <= set(p.get("ipv4") or []) | set(p.get("ipv6") or []):
                return p["id"]
        return "custom"

    # ---------- применение ----------

    def _set(self, plan: list[tuple[Adapter, list[str]]], doh: str = "") -> None:
        """Прописать адаптерам адреса (пустой список — DNS от роутера).
        С шаблоном DoH делаем то же, что окно «Параметры» Windows 11 в режиме «только шифрованный»:
        запоминаем шаблон для каждого адреса и отмечаем адреса адаптера флагом DohFlags=1."""
        q = system.ps_quote
        lines = []
        if doh:
            for s in sorted({s for _, addrs in plan for s in addrs}):
                args = f"-ServerAddress {q(s)} -DohTemplate {q(doh)} -AllowFallbackToUdp $false -AutoUpgrade $true"
                lines.append(f"if (Get-DnsClientDohServerAddress -ServerAddress {q(s)} -ErrorAction SilentlyContinue) "
                             f"{{ Set-DnsClientDohServerAddress {args} | Out-Null }} "
                             f"else {{ Add-DnsClientDohServerAddress {args} | Out-Null }}")
        for a, addrs in plan:
            key = rf"{DOH_KEY}\{a.guid}\DohInterfaceSettings"
            lines.append(f"Set-DnsClientServerAddress -InterfaceIndex {a.index} -ResetServerAddresses")
            if DOH_SUPPORTED and a.guid:   # отметки DoH от прошлого профиля
                lines.append(f"Remove-Item -LiteralPath {q(key)} -Recurse -Force -ErrorAction SilentlyContinue")
            if not addrs:
                continue
            quoted = ",".join(q(x) for x in addrs)
            lines.append(f"Set-DnsClientServerAddress -InterfaceIndex {a.index} -ServerAddresses @({quoted})")
            if doh and a.guid:
                for s in addrs:
                    k = rf"{key}\{'Doh6' if ':' in s else 'Doh'}\{s}"
                    lines.append(f"New-Item -Path {q(k)} -Force | Out-Null")
                    lines.append(f"New-ItemProperty -LiteralPath {q(k)} -Name DohFlags -Value 1 -PropertyType QWord "
                                 f"-Force | Out-Null")
        lines.append("Clear-DnsClientCache")
        rc, _, err = system.powershell("; ".join(lines), timeout=60)
        if rc != 0:
            raise DnsError(err.strip().splitlines()[0] if err.strip() else "Не удалось изменить DNS")

    def _backup(self, adapters: list[Adapter]) -> None:
        if paths.DNS_BACKUP_FILE.exists():
            return
        write_json(paths.DNS_BACKUP_FILE, {
            "saved_at": time.strftime("%d.%m.%Y %H:%M"),
            "adapters": {a.guid: {"alias": a.alias, "ipv4": a.manual4, "ipv6": a.manual6} for a in adapters},
        })

    def apply(self, profile_id: str) -> dict:
        """Применить профиль. Ставятся только адреса, которые ответили с этого компьютера,
        а IPv6 — только адаптерам, у которых есть IPv6. Если не ответил никто, DNS не трогаем:
        иначе пропал бы интернет."""
        profile = self.get_profile(profile_id)
        if not profile:
            raise DnsError("Профиль не найден")
        v4, v6 = list(profile.get("ipv4") or []), list(profile.get("ipv6") or [])
        if not v4 and not v6:
            raise DnsError("В профиле нет адресов")
        adapters = self.adapters()
        if not adapters:
            raise DnsError("Нет активных сетевых подключений")
        doh = doh_template(profile)
        has_v6 = any(a.v6net for a in adapters)
        servers = v4 + (v6 if has_v6 else [])
        alive = self.check(servers, doh)
        doh_blocked = False
        if doh and not any(ms is not None for ms in alive.values()):
            # DoH не прошёл ни к одному адресу. Если обычные запросы проходят — значит,
            # провайдер режет именно шифрование: ставим без него, чем не ставить вовсе.
            plain = self.check(servers)
            if any(ms is not None for ms in plain.values()):
                alive, doh, doh_blocked = plain, "", True
        v4 = [s for s in v4 if alive.get(s) is not None]
        v6 = [s for s in v6 if alive.get(s) is not None]
        if not v4 and not v6:
            how = "ни по DoH, ни обычным запросом" if doh_template(profile) else "на проверочный запрос"
            raise DnsError(f"{profile['name']} не отвечает {how}. DNS не менял, чтобы не пропал интернет")
        self._backup(adapters)
        self._set([(a, v4 + (v6 if a.v6net else []) or v6) for a in adapters], doh)
        log.info("DNS: применён профиль %s (%s)%s%s", profile["name"], ", ".join(v4 + v6), " через DoH" if doh else "",
                 " — DoH у провайдера не проходит, без шифрования" if doh_blocked else "")
        return {"profile": profile, "doh": bool(doh), "doh_blocked": doh_blocked, "v4": v4, "v6": v6,
                "v6_skipped": bool(profile.get("ipv6")) and not v6}

    def set_auto(self) -> None:
        adapters = self.adapters()
        self._backup(adapters)
        self._set([(a, []) for a in adapters])
        log.info("DNS: автоматически (от роутера/провайдера)")

    def has_backup(self) -> bool:
        return paths.DNS_BACKUP_FILE.exists()

    def restore(self) -> None:
        backup = read_json(paths.DNS_BACKUP_FILE, None)
        if not backup:
            raise DnsError("Исходные настройки не сохранены")
        saved = backup.get("adapters", {})
        for a in self.adapters():
            entry = saved.get(a.guid)
            if entry is None:
                continue
            self._set([(a, list(entry.get("ipv4") or []) + list(entry.get("ipv6") or []))])
        paths.DNS_BACKUP_FILE.unlink(missing_ok=True)
        log.info("DNS: восстановлены исходные настройки")

    # ---------- проверка серверов ----------

    @staticmethod
    def _query(server: str, domain: str, timeout: float) -> tuple[bytes, float] | None:
        """Отправить DNS-запрос (тип A) напрямую серверу. Возвращает ответ и задержку в мс."""
        tid = random.randint(0, 0xFFFF)
        packet = _packet(domain, tid)
        family = socket.AF_INET6 if ":" in server else socket.AF_INET
        try:
            with socket.socket(family, socket.SOCK_DGRAM) as s:
                s.settimeout(timeout)
                start = time.perf_counter()
                s.sendto(packet, (server, 53))
                while True:
                    data, _ = s.recvfrom(4096)
                    if len(data) >= 12 and struct.unpack(">H", data[:2])[0] == tid and data[2] & 0x80:
                        return data, (time.perf_counter() - start) * 1000
        except OSError:
            return None

    @staticmethod
    def ping(server: str, domain: str = "www.google.com", timeout: float = 2.0, doh: str = "") -> float | None:
        """Жив ли DNS-сервер: задержка ответа в мс или None.
        С шаблоном DoH проверяем именно DoH: так Windows и будет спрашивать этот сервер."""
        if doh:
            return DnsService.doh_ping(server, doh, domain, timeout)
        res = DnsService._query(server, domain, timeout)
        return res[1] if res and _answered(res[0]) else None

    @staticmethod
    def _doh_query(server: str, template: str, domain: str, timeout: float,
                   warm: bool = False) -> tuple[bytes, float] | None:
        """DoH-запрос прямо на IP сервера, как делает Windows (имя из шаблона нужно только для TLS).
        warm — сначала открыть соединение лишним запросом, чтобы задержка была чистым ответом DNS."""
        import httpx   # тяжёлая библиотека: грузим, только когда нужна
        try:
            parts = urllib.parse.urlsplit(template.strip())
            host = parts.hostname
            if parts.scheme != "https" or not host:
                return None
            port = f":{parts.port}" if parts.port else ""
            ip = f"[{server}]" if ":" in server else server
            url = f"https://{ip}{port}{parts.path or '/'}" + (f"?{parts.query}" if parts.query else "")
            dns = base64.urlsafe_b64encode(_packet(domain, 0)).rstrip(b"=").decode()
            headers = {"Host": host + port, "Accept": "application/dns-message", "User-Agent": net.USER_AGENT}
            res = None
            with httpx.Client(http2=True, verify=_doh_context(), timeout=timeout, trust_env=False) as client:
                for _ in range(2 if warm else 1):
                    start = time.perf_counter()
                    r = client.get(url, params={"dns": dns}, headers=headers, extensions={"sni_hostname": host})
                    if r.status_code != 200 or not _answered(r.content):
                        return None
                    res = r.content, (time.perf_counter() - start) * 1000
            return res
        except (httpx.HTTPError, OSError, ValueError):
            return None

    @staticmethod
    def doh_ping(server: str, template: str, domain: str = "www.google.com", timeout: float = 2.5) -> float | None:
        res = DnsService._doh_query(server, template, domain, timeout, warm=True)
        return res[1] if res else None

    @staticmethod
    def lookup(server: str, name: str, doh: str = "", timeout: float = 3.0) -> list[str] | None:
        """IPv4-адреса имени от конкретного сервера (через DoH, если есть шаблон). None — сервер не ответил."""
        res = DnsService._doh_query(server, doh, name, timeout) if doh else DnsService._query(server, name, timeout)
        return _parse_a(res[0]) if res and _answered(res[0]) else None

    @staticmethod
    def resolve_a(domain: str, server: str, timeout: float = 3.0) -> list[str]:
        """IPv4-адреса домена от конкретного DNS-сервера (в обход системного DNS)."""
        res = DnsService._query(server, domain, timeout)
        return _parse_a(res[0]) if res else []

    def check(self, servers: list[str], doh: str = "") -> dict[str, float | None]:
        """Проверить несколько серверов одного профиля параллельно."""
        if not servers:
            return {}
        with ThreadPoolExecutor(max_workers=min(len(servers), 12)) as pool:
            return dict(zip(servers, pool.map(lambda s: self.ping(s, timeout=2.5, doh=doh), servers)))

    def alive(self, profile: dict, doh: bool = True) -> bool:
        """Отвечает ли хоть один сервер профиля (две попытки).
        doh=False — профиль стоит без шифрования (провайдер режет DoH), проверяем так же."""
        servers = list(profile.get("ipv4") or []) + list(profile.get("ipv6") or [])
        for _ in range(2):
            if any(ms is not None for ms in self.check(servers, doh_template(profile) if doh else "").values()):
                return True
        return False

    def _ping_any(self, server: str, doh: str) -> tuple[float | None, bool]:
        """Задержка сервера и признак «ответил только без шифрования» (DoH у провайдера не проходит)."""
        ms = self.ping(server, timeout=2.5, doh=doh)
        if ms is None and doh:
            ms = self.ping(server, timeout=2.5)
            return ms, ms is not None
        return ms, False

    @staticmethod
    def ai_reference() -> dict[str, set[str]]:
        """Настоящие адреса проверочных сайтов (подсети /16): у нескольких независимых DNS."""
        ref: dict[str, set[str]] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            for name in AI_PROBES:
                answers = pool.map(lambda src, n=name: DnsService.lookup(src[0], n, src[1]), AI_REFERENCE)
                ref[name] = {_net16(ip) for ips in answers if ips for ip in ips if ip != "0.0.0.0"}
        return ref

    def ai_status(self, profile: dict, reference: dict[str, set[str]], doh: str) -> str:
        """Открывает ли профиль нейросети. 'open' — отдаёт адреса прокси (нейросети откроются),
        'plain' — настоящие адреса, 'blocked' — 0.0.0.0 (сервис выключен), '' — не узнать."""
        for server in profile.get("ipv4") or []:
            answers = {n: self.lookup(server, n, doh) for n in AI_PROBES}
            if any(a is None for a in answers.values()):
                continue                      # этот адрес не ответил — пробуем следующий
            ips = {ip for a in answers.values() for ip in a}
            if not ips or ips <= {"0.0.0.0", "127.0.0.1"}:
                return "blocked"
            known = [n for n in AI_PROBES if reference.get(n) and answers[n]]
            if not known:
                return ""
            moved = [n for n in known if not {_net16(ip) for ip in answers[n]} & reference[n]]
            return "open" if moved else "plain"
        return ""

    def check_all(self) -> dict:
        """Проверка всех профилей разом.
        ping  — задержка каждого сервера (с шаблоном DoH — через DoH, а если DoH режут — обычным запросом);
        plain — серверы, которые ответили только без шифрования;
        ai    — открывает ли каждый профиль нейросети и каким путём проверяли (без шифрования или нет)."""
        jobs: dict[str, str] = {}
        profiles = self.profiles()
        for p in profiles:
            for s in (p.get("ipv4") or []) + (p.get("ipv6") or []):
                jobs.setdefault(s, doh_template(p))
        with ThreadPoolExecutor(max_workers=12) as pool:
            ref_job = pool.submit(self.ai_reference)
            results = dict(zip(jobs, pool.map(lambda s: self._ping_any(s, jobs[s]), jobs)))
            ping = {s: ms for s, (ms, _) in results.items()}
            plain = {s for s, (_, only_plain) in results.items() if only_plain}
            reference = ref_job.result()

            def ai(p: dict) -> tuple[str, bool]:
                doh = doh_template(p)
                # Проверяем тем же путём, каким Windows будет ходить: DoH, если он проходит
                if doh and not any(ping.get(s) is not None and s not in plain for s in p.get("ipv4") or []):
                    doh = ""
                return self.ai_status(p, reference, doh), not doh

            ai_res = dict(zip((p["id"] for p in profiles), pool.map(ai, profiles)))
        return {"ping": ping, "plain": plain, "ai": ai_res}

    # ---------- Xbox DNS ----------

    @staticmethod
    def fetch_xbox_site() -> tuple[list[str], list[str]]:
        """Достаёт текущие адреса с xbox-dns.ru (их показывают крупно на главной).
        Если системный DNS не работает (например, упал сам Xbox DNS), адрес сайта
        узнаём у запасных DNS-серверов напрямую."""
        try:
            html = net.get_text(XBOX_SITE, timeout=15)
        except OSError:
            html = ""
            host = XBOX_SITE.split("/")[2]
            for server in FALLBACK_RESOLVERS:
                ips = DnsService.resolve_a(host, server)
                if not ips:
                    continue
                try:
                    html = net.get_text_pinned(XBOX_SITE, ips[0])
                    break
                except OSError:
                    continue
            if not html:
                raise DnsError("Сайт xbox-dns.ru недоступен")

        def pick(pattern: str) -> list[str]:
            found = []
            for m in re.findall(pattern, html):
                try:
                    if ipaddress.ip_address(m).is_global and m not in found:
                        found.append(m)
                except ValueError:
                    continue
            return found[:2]

        v4 = pick(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
        v6 = pick(r"(?<![0-9A-Za-z:])([0-9a-fA-F]{1,4}(?::[0-9a-fA-F]{0,4}){2,7})(?![0-9A-Za-z:])")
        if not v4:
            raise DnsError("На сайте не нашлось адресов — возможно, изменилась страница")
        return v4, v6
