"""Проверка доступности сайтов — как «Run Tests → Standard» у Flowseal (utils/targets.txt).

Каждый адрес проверяется тремя запросами curl: HTTP/1.1, TLS 1.2, TLS 1.3.
Дополнительно замеряется время ответа: при равном счёте лучше та стратегия,
через которую сайты открываются быстрее.
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fleethub import system

CURL = str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "curl.exe")
TIMEOUT = 4

TESTS = [
    ("HTTP", ["--http1.1"]),
    ("TLS1.2", ["--tlsv1.2", "--tls-max", "1.2"]),
    ("TLS1.3", ["--tlsv1.3", "--tls-max", "1.3"]),
]

DEFAULT_TARGETS = [
    ("Discord", "discord.com", "https://discord.com"),
    ("Discord", "gateway.discord.gg", "https://gateway.discord.gg"),
    ("YouTube", "youtube.com", "https://www.youtube.com"),
    ("YouTube", "googlevideo", "https://redirector.googlevideo.com"),
    ("Google", "google.com", "https://www.google.com"),
    ("Cloudflare", "cloudflare.com", "https://www.cloudflare.com"),
]

# Сайты, которые не блокируются: по ним понимаем, есть ли интернет вообще
INTERNET_PROBES = [("ya.ru", 443), ("vk.com", 443), ("1.1.1.1", 443)]


@dataclass
class Target:
    group: str
    name: str
    url: str


@dataclass
class Result:
    ok: int = 0
    total: int = 0
    ms: float = 0.0                                            # среднее время удачного ответа
    groups: dict[str, list[int]] = field(default_factory=dict)  # группа → [ok, total]
    details: dict[str, dict[str, str]] = field(default_factory=dict)

    @property
    def ratio(self) -> float:
        return self.ok / self.total if self.total else 0.0

    def to_dict(self) -> dict:
        return {"ok": self.ok, "total": self.total, "ms": round(self.ms), "groups": self.groups}


def load_targets(zapret_dir: Path) -> list[Target]:
    """Читает utils/targets.txt Flowseal. Группы берутся из заголовков «### Discord»."""
    f = zapret_dir / "utils" / "targets.txt"
    targets: list[Target] = []
    group = "Другое"
    try:
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith("###"):
                group = line.strip("# ").split("(")[0].strip() or group
                continue
            m = re.match(r'^(\w+)\s*=\s*"(https?://[^"]+)"', line)
            if m:
                targets.append(Target(group, m.group(1), m.group(2)))
    except OSError:
        pass
    return targets or [Target(*t) for t in DEFAULT_TARGETS]


def internet_ok(timeout: float = 3) -> bool:
    """Есть ли интернет вообще (не заблокированные адреса)."""
    for host, port in INTERNET_PROBES:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def wait_for_internet(max_wait: float = 90, cancel=None) -> bool:
    """После включения ПК сеть поднимается не сразу — ждём до max_wait секунд."""
    deadline = time.time() + max_wait
    while time.time() < deadline:
        if cancel and cancel.is_set():
            return False
        if internet_ok():
            return True
        time.sleep(5)
    return False


def _check(url: str, args: list[str]) -> tuple[str, float]:
    cmd = [CURL, "-I", "-s", "-m", str(TIMEOUT), "-o", "NUL", "-w", "%{http_code} %{time_total}",
           "--show-error", *args, url]
    try:
        res = system.run(cmd, timeout=TIMEOUT + 6)
    except (OSError, subprocess.SubprocessError):
        return "ERROR", 0.0
    err = system.decode(res.stderr)
    if re.search(r"Could not resolve host|certificate|self[- ]?signed|unable to get local issuer", err, re.I):
        return "SSL", 0.0
    if re.search(r"does not support|not supported|unsupported protocol|Unrecognized option|Unknown option|"
                 r"unsupported option|unsupported feature", err, re.I):
        return "UNSUP", 0.0
    if res.returncode != 0:
        return "ERROR", 0.0
    try:
        seconds = float(system.decode(res.stdout).split()[-1].replace(",", "."))
    except (ValueError, IndexError):
        seconds = 0.0
    return "OK", seconds * 1000


def run_checks(targets: list[Target], cancel=None) -> Result:
    jobs = [(t, label, args) for t in targets for label, args in TESTS]
    result = Result()
    times: list[float] = []
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [(t, label, pool.submit(_check, t.url, args)) for t, label, args in jobs]
        for t, label, fut in futures:
            status, ms = fut.result() if not (cancel and cancel.is_set()) else ("ERROR", 0.0)
            result.details.setdefault(t.name, {})[label] = status
            if status == "UNSUP":
                continue
            g = result.groups.setdefault(t.group, [0, 0])
            g[1] += 1
            result.total += 1
            if status == "OK":
                g[0] += 1
                result.ok += 1
                times.append(ms)
    result.ms = sum(times) / len(times) if times else 0.0
    return result
