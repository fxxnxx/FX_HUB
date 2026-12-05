"""Сеть: запросы и загрузки (без GitHub API, чтобы не упираться в его лимиты)."""
from __future__ import annotations

import http.client
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

import certifi

USER_AGENT = "FLEETHUB/1.0 (+personal use)"
_ctx = ssl.create_default_context(cafile=certifi.where())


def _open(url: str, timeout: float, method: str = "GET"):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
    return urllib.request.urlopen(req, timeout=timeout, context=_ctx)


def get_text(url: str, timeout: float = 15) -> str:
    with _open(url, timeout) as r:
        return r.read().decode("utf-8", errors="replace")


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS к заранее известному IP (с правильным именем сайта в TLS)."""

    def __init__(self, host: str, ip: str, timeout: float):
        super().__init__(host, timeout=timeout, context=_ctx)
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def get_text_pinned(url: str, ip: str, timeout: float = 15) -> str:
    """GET по IP в обход системного DNS (когда он не работает)."""
    parts = urllib.parse.urlsplit(url)
    conn = _PinnedHTTPS(parts.hostname, ip, timeout)
    try:
        conn.request("GET", parts.path or "/", headers={"User-Agent": USER_AGENT, "Host": parts.hostname})
        resp = conn.getresponse()
        if resp.status >= 400:
            raise OSError(f"HTTP {resp.status}")
        return resp.read().decode("utf-8", errors="replace")
    finally:
        conn.close()


def download(url: str, dest: Path, progress: Callable[[int, int], None] | None = None, timeout: float = 30) -> Path:
    """Скачать файл во временный .part, затем переименовать."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    with _open(url, timeout) as r, open(part, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(64 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    part.replace(dest)
    return dest


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def latest_release_tag(repo: str, timeout: float = 15) -> str:
    """Тег последнего релиза: GitHub отвечает редиректом /releases/latest → /releases/tag/X.
    Так не тратится лимит GitHub API."""
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.HTTPSHandler(context=_ctx))
    req = urllib.request.Request(f"https://github.com/{repo}/releases/latest", method="HEAD",
                                 headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(req, timeout=timeout) as r:
            location = r.geturl()
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise
        location = e.headers.get("Location", "")
    m = re.search(r"/releases/tag/([^/?#]+)", location)
    if not m:
        raise RuntimeError(f"Не удалось определить последнюю версию {repo}")
    return urllib.request.unquote(m.group(1))


def release_tags(repo: str, timeout: float = 15) -> list[str]:
    """Теги последних релизов (новые первыми) из RSS-ленты — тоже без GitHub API."""
    text = get_text(f"https://github.com/{repo}/releases.atom", timeout)
    tags: list[str] = []
    for m in re.finditer(r"/" + re.escape(repo) + r"/releases/tag/([^\"/?#<]+)", text):
        tag = urllib.request.unquote(m.group(1))
        if tag not in tags:
            tags.append(tag)
    return tags


def version_key(v: str) -> tuple:
    """'1.10.3' > '1.9.9d'; 'v1.10.4' → (1, 10, 4)."""
    parts = re.findall(r"\d+|[a-z]+", v.lower().lstrip("v"))
    return tuple((0, int(p)) if p.isdigit() else (-1, p) for p in parts)
