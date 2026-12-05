"""DNS: что стоит сейчас, профили (добавить/изменить/удалить), проверка, сервисы через hosts и Xbox DNS."""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QDialog, QGridLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from fx_hub import paths, system
from fx_hub.services import geohosts
from fx_hub.services.dns import DOH_SUPPORTED, OUTAGES, XBOX_CHANNEL, XBOX_SITE, DnsService, valid_doh, valid_ip
from fx_hub.ui import theme
from fx_hub.ui.widgets import (Dialog, Group, IconLink, Page, Row, ToggleSwitch, badge_label, button, confirm, label,
                               open_link, section, set_prop)

MONO = "font-family: 'Cascadia Mono', Consolas; font-size: 12px"


def has_ipv6(hub) -> bool | None:
    """Есть ли в сети IPv6. None — ещё не знаем (адаптеры не прочитаны)."""
    if not hub.dns_adapters:
        return None
    return any(a.v6net for a in hub.dns_adapters)


def _addr(server: str, ping: dict, dim: bool = False, plain: bool = False) -> str:
    if dim or server not in ping:
        return f'<span style="{MONO}; color:{theme.TEXT_3 if dim else theme.TEXT_2}">{server}</span>'
    ms = ping[server]
    if ms is None:
        return (f'<span style="color:{theme.ERR}">●</span> <span style="{MONO}; color:{theme.TEXT_2}">{server}</span>'
                f' <span style="color:{theme.ERR}">нет ответа</span>')
    color = theme.WARN if plain else theme.OK if ms < 80 else theme.WARN
    extra = f' <span style="color:{theme.WARN}">без DoH</span>' if plain else ""
    return (f'<span style="color:{color}">●</span> <span style="{MONO}; color:{theme.TEXT_2}">{server}</span>'
            f' <span style="color:{theme.TEXT_3}">{ms:.0f} мс</span>{extra}')


def _ai_line(status: str, plain: bool) -> str:
    """Строка «Нейросети: …» по результату проверки профиля."""
    if status == "open":
        return f'<span style="color:{theme.OK}">●</span> Нейросети открывает'
    if status == "blocked":
        return (f'<span style="color:{theme.ERR}">●</span> Нейросети не откроются: '
                f'сервис отдаёт 0.0.0.0, похоже, он сейчас выключен')
    if status == "plain":
        tail = " — без шифрования провайдер мог подменить ответ" if plain else ""
        return f'<span style="color:{theme.TEXT_3}">Нейросети не открывает{tail}</span>'
    return ""


def _plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    return few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many


class ProfileDialog(Dialog):
    def __init__(self, parent, profile: dict | None = None):
        super().__init__(parent, "Изменить профиль" if profile else "Новый профиль DNS",
                         "Адреса и шаблон DoH берите со страницы сервиса или из его Telegram-канала.")
        self.setMinimumWidth(520)
        self.profile = dict(profile or {})
        self.name = QLineEdit(self.profile.get("name", ""))
        self.name.setPlaceholderText("Например: Xbox DNS — новые")
        v4 = list(self.profile.get("ipv4") or []) + ["", ""]
        v6 = list(self.profile.get("ipv6") or []) + ["", ""]
        self.v4 = [QLineEdit(v4[0]), QLineEdit(v4[1])]
        self.v6 = [QLineEdit(v6[0]), QLineEdit(v6[1])]
        self.doh = QLineEdit(self.profile.get("doh", ""))
        self.doh.setPlaceholderText("https://сервер/dns-query — необязательно")
        for w in self.v4 + self.v6 + [self.doh]:
            w.setProperty("mono", True)
        self.v4[0].setPlaceholderText("основной")
        self.v4[1].setPlaceholderText("запасной")
        self.v6[0].setPlaceholderText("необязательно")
        self.v6[1].setPlaceholderText("необязательно")
        self.note = QLineEdit(self.profile.get("note", ""))
        self.note.setPlaceholderText("Необязательно")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        rows = [("Название", [self.name]), ("IPv4", self.v4), ("IPv6", self.v6), ("Шаблон DoH", [self.doh]),
                ("Заметка", [self.note])]
        for i, (title, fields) in enumerate(rows):
            grid.addWidget(label(title, "muted"), i, 0)
            if len(fields) == 1:
                grid.addWidget(fields[0], i, 1, 1, 2)
            else:
                grid.addWidget(fields[0], i, 1)
                grid.addWidget(fields[1], i, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 1)
        self.content.addSpacing(6)
        self.content.addLayout(grid)
        hint = ("С шаблоном DoH запросы к серверу шифруются, и провайдер не может их подменить. "
                "IPv6-адреса ставятся, только если в сети есть IPv6.")
        if not DOH_SUPPORTED:
            hint += " DoH есть только в Windows 11: здесь адреса поставятся без шифрования."
        self.content.addWidget(label(hint, "faint", wrap=True))
        self.error = label("", "error", wrap=True)
        self.error.hide()
        self.content.addWidget(self.error)
        self.add_button("Отмена", "ghost", self.reject)
        self.add_button("Сохранить", "primary", self._save).setDefault(True)

    def _fail(self, text: str) -> None:
        self.error.setText(text)
        self.error.show()

    def _save(self) -> None:
        name = self.name.text().strip()
        ok = True
        for widgets, version in ((self.v4, 4), (self.v6, 6)):
            for w in widgets:
                bad = bool(w.text().strip()) and not valid_ip(w.text(), version)
                set_prop(w, "invalid", bad)
                ok &= not bad
        doh = self.doh.text().strip()
        bad_doh = bool(doh) and not valid_doh(doh)
        set_prop(self.doh, "invalid", bad_doh)
        v4 = [w.text().strip() for w in self.v4 if w.text().strip()]
        v6 = [w.text().strip() for w in self.v6 if w.text().strip()]
        if not name:
            return self._fail("Введите название")
        if not v4:
            return self._fail("Нужен хотя бы один IPv4-адрес")
        if not ok:
            return self._fail("Проверьте адреса, подсвеченные красным")
        if bad_doh:
            return self._fail("Шаблон DoH — это адрес вида https://сервер/dns-query")
        self.profile.update({"name": name, "ipv4": v4, "ipv6": v6, "doh": doh, "note": self.note.text().strip()})
        self.accept()


class ProfileRow(Row):
    def __init__(self, page: "DnsPage", profile: dict):
        right = []
        outage = OUTAGES.get(profile["id"])
        if outage:
            right.append(button("Подробнее", "ghost", icon="send", on_click=lambda: open_link(outage),
                                tooltip="Объявление в Telegram-канале"))
        if profile.get("site"):
            right.append(IconLink("external", profile["site"], "Сайт сервиса"))
        apply_btn = button("Применить", on_click=lambda: page.hub.apply_dns(profile["id"]))
        apply_btn.setMinimumWidth(104)
        edit = button("", "icon", icon="edit", on_click=lambda: page.edit(profile), tooltip="Изменить")
        delete = button("", "icon", icon="trash", on_click=lambda: page.delete(profile), tooltip="Удалить")
        super().__init__(profile["name"], "", *right, apply_btn, edit, delete, min_height=64)
        self.page, self.profile, self.apply_btn = page, profile, apply_btn
        self.title_lbl.setStyleSheet("font-weight: 600;")
        if outage:
            self.add_badge(badge_label("Временно недоступен", "warn"))

    def update_row(self, active: bool, ping: dict, busy: bool, ipv6: bool | None, plain: set,
                   ai: tuple[str, bool] | None) -> None:
        set_prop(self, "active", active)
        p = self.profile
        no_v6 = ipv6 is False
        lines = [p["note"]] if p.get("note") else []
        lines.append("&nbsp;&nbsp;&nbsp;".join(_addr(s, ping, plain=s in plain) for s in p.get("ipv4") or []))
        if p.get("ipv6"):
            v6 = "&nbsp;&nbsp;&nbsp;".join(_addr(s, ping, dim=no_v6) for s in p["ipv6"])
            if no_v6:
                v6 += f'&nbsp;&nbsp;<span style="color:{theme.TEXT_3}">· не ставятся: в сети нет IPv6</span>'
            lines.append(v6)
        doh = (p.get("doh") or "").strip()
        if doh:
            extra = "" if DOH_SUPPORTED else " · нужен Windows 11"
            lines.append(f'<span style="color:{theme.TEXT_3}">DoH</span>&nbsp; '
                         f'<span style="{MONO}; color:{theme.TEXT_3}">{doh}</span>'
                         f'<span style="color:{theme.TEXT_3}">{extra}</span>')
        if ai and _ai_line(*ai):
            lines.append(_ai_line(*ai))
        self.set_sub("<br>".join(lines))
        self.apply_btn.setText("Активен" if active else "Применить")
        set_prop(self.apply_btn, "kind", "ghost" if active else "")
        self.apply_btn.setEnabled(not active and not busy)


def load_logo(path) -> tuple[QImage, bool] | None:
    """Картинка логотипа и признак «нужна светлая подложка»: тёмный значок на прозрачном фоне
    (например, чёрный логотип) иначе пропал бы на тёмном окне."""
    img = QImage(str(path))
    if img.isNull():
        return None
    img = img.convertToFormat(QImage.Format_ARGB32)
    step = max(1, img.width() // 32)
    total = clear = opaque = 0
    lum = 0.0
    for y in range(0, img.height(), step):
        for x in range(0, img.width(), step):
            c = img.pixelColor(x, y)
            total += 1
            if c.alphaF() < 0.5:
                clear += 1
            else:
                opaque += 1
                lum += 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()
    return img, bool(opaque) and clear / total > 0.15 and lum / opaque < 0.3


class ServiceIcon(QWidget):
    """Логотип сервиса 20×20 со скруглёнными углами. Пока логотипа нет — первая буква названия."""

    SIZE = 20

    def __init__(self, title: str):
        super().__init__()
        self.setFixedSize(self.SIZE, self.SIZE)
        self.letter = (title.strip()[:1] or "?").upper()
        self.logo: tuple[QImage, bool] | None = None

    def set_logo(self, logo: tuple[QImage, bool] | None) -> None:
        self.logo = logo
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(0, 0, self.SIZE, self.SIZE)
        shape = QPainterPath()
        shape.addRoundedRect(r, 5, 5)
        if not self.logo:
            p.fillPath(shape, QColor(theme.SURFACE_3))
            p.setPen(QColor(theme.TEXT_2))
            p.setFont(theme.font(10, QFont.DemiBold))
            p.drawText(r, Qt.AlignCenter, self.letter)
            return
        img, tile = self.logo
        p.setClipPath(shape)
        if tile:
            p.fillPath(shape, QColor(theme.TEXT))
            p.drawImage(r.adjusted(2, 2, -2, -2), img)
        else:
            p.drawImage(r, img)


class ServicesDialog(Dialog):
    """Выбор сервисов, которые пойдут через hosts. Нейросети отдельной группой, есть поиск и логотипы."""

    def __init__(self, parent, hub, sections: list, selected: list[str]):
        super().__init__(parent, "Сервисы через hosts",
                         "Отметьте, что должно открываться через прокси GeoHideDNS. Список ведут его авторы, "
                         "FX HUB сам подтягивает свежие адреса.")
        self.setMinimumWidth(560)
        self.hub = hub
        self.sections = sections
        self.state = {sec.name: sec.name in selected for sec in sections}
        self.logos: dict[str, tuple[QImage, bool]] = {}   # раздел → готовый логотип
        self.icons: dict[str, ServiceIcon] = {}           # раздел → значок в показанной сейчас строке
        self._load_logos()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск: chatgpt, spotify…")
        self.search.textChanged.connect(self._fill)
        self.content.addSpacing(4)
        self.content.addWidget(self.search)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumHeight(420)
        holder = QWidget()
        holder.setObjectName("Page")      # фон как у окна, а не светлый по умолчанию
        self.list = QVBoxLayout(holder)
        self.list.setContentsMargins(0, 0, 6, 0)
        self.list.setSpacing(6)
        self.ai_group, self.other_group = Group(), Group()
        self.ai_head, self.other_head = section("Нейросети"), section("Остальные сервисы")
        self.list.addLayout(self.ai_head)
        self.list.addWidget(self.ai_group)
        self.list.addSpacing(6)
        self.list.addLayout(self.other_head)
        self.list.addWidget(self.other_group)
        self.list.addStretch(1)
        scroll.setWidget(holder)
        self.content.addWidget(scroll)
        self.count = label("", "faint")
        self.buttons.insertWidget(0, self.count)
        # Enter в поиске не должен закрывать окно
        for b in (self.add_button("Отмена", "ghost", self.reject), self.add_button("Сохранить", "primary", self.accept)):
            b.setAutoDefault(False)
        self._fill()

    def _load_logos(self) -> None:
        """Логотипы из кэша — сразу, недостающие — в фоне: строки обновятся сами, когда скачаются."""
        missing = []
        for sec in self.sections:
            host = sec.icon_host
            if not host:
                continue
            path = geohosts.icon_path(host)
            if not path.exists():
                missing.append((sec.name, host))
            elif path.stat().st_size and (logo := load_logo(path)):
                self.logos[sec.name] = logo
        if missing:
            self.hub.run_bg(lambda: self._fetch(missing), error=lambda e: None)

    def _fetch(self, missing: list[tuple[str, str]]) -> None:
        # Работает в фоновом потоке: каждую скачанную картинку отдаём окну по мере готовности
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = {pool.submit(geohosts.fetch_icon, host): name for name, host in missing}
            for job in as_completed(jobs):
                path = job.result()
                if path:
                    self.hub.call_in_ui(self._logo_ready, (jobs[job], path))

    def _logo_ready(self, item) -> None:
        name, path = item
        try:
            logo = load_logo(path)
            if logo:
                self.logos[name] = logo
                if name in self.icons:
                    self.icons[name].set_logo(logo)
        except RuntimeError:
            pass   # окно уже закрыли — строк больше нет

    def _fill(self) -> None:
        query = self.search.text().strip().lower()
        self.icons.clear()
        for group, head, ai in ((self.ai_group, self.ai_head, True), (self.other_group, self.other_head, False)):
            group.clear()
            shown = 0
            for sec in self.sections:
                if sec.is_ai != ai or (query and query not in sec.name.lower()):
                    continue
                sw = ToggleSwitch(self.state[sec.name])
                sw.toggled.connect(lambda on, name=sec.name: self._set(name, on))
                n = sec.domains
                row = Row(sec.title, f"{n} {_plural(n, 'домен', 'домена', 'доменов')}", sw, min_height=44)
                icon = ServiceIcon(sec.title)
                icon.set_logo(self.logos.get(sec.name))
                row.layout().insertWidget(0, icon, 0, Qt.AlignVCenter)
                self.icons[sec.name] = icon
                group.add(row)
                shown += 1
            group.setVisible(bool(shown))
            for i in range(head.count()):
                w = head.itemAt(i).widget()
                if w:
                    w.setVisible(bool(shown))
        self._count()

    def _set(self, name: str, on: bool) -> None:
        self.state[name] = on
        self._count()

    def _count(self) -> None:
        n = sum(self.state.values())
        self.count.setText(f"Выбрано: {n}" if n else "Ничего не выбрано")

    def chosen(self) -> list[str]:
        return [sec.name for sec in self.sections if self.state[sec.name]]


class DnsPage(Page):
    def __init__(self, hub):
        super().__init__("DNS", "DNS-сервер решает, куда на самом деле идут запросы к сайтам. Xbox DNS, Comss DNS "
                                "и DNS-AI открывают нейросети и игры без VPN. Перестало открываться — "
                                "переключитесь на другой.")
        self.hub = hub
        self.rows: list[ProfileRow] = []

        # --- сейчас ---
        cur = Group()
        self.current_row = Row("Сетевое подключение", "")
        self.active_lbl = label("", "muted")
        self.current_row.right.addWidget(self.active_lbl)
        cur.add(self.current_row)
        self.btn_restore = button("Вернуть как было", "ghost", icon="rollback", on_click=self._restore,
                                  tooltip="Настройки DNS до первого изменения из FX_HUB")
        cur.add(Row("Сброс", "Отдать DNS роутеру/провайдеру или вернуть исходные настройки",
                    self.btn_restore, button("Автоматически", on_click=hub.dns_auto)))
        self.add_section("Сейчас", cur)

        # --- профили ---
        self.prof = Group()
        self.add_section("Профили", self.prof,
                         button("Проверить", "ghost", icon="activity", on_click=hub.ping_dns,
                                tooltip="Отправить тестовый запрос каждому серверу (с DoH — через DoH)"),
                         button("Добавить", "ghost", icon="plus", on_click=lambda: self.edit(None)))

        # --- сервисы через hosts ---
        geo = Group()
        self.geo_toggle = ToggleSwitch(hub.geohosts.enabled)
        self.geo_toggle.clicked.connect(lambda on: hub.set_geohosts(enabled=on))
        geo.add(Row("Сервисы через hosts",
                    "Выбранные сайты откроются через прокси GeoHideDNS, а провайдер не сможет подменить их адреса. "
                    "Работает поверх любого DNS, остальной интернет не меняется", self.geo_toggle))
        self.geo_pick = button("Выбрать", on_click=self._pick_services)
        self.geo_row = Row("Выбрано", "", self.geo_pick)
        geo.add(self.geo_row)
        self.geo_refresh = button("Обновить", "ghost", icon="refresh", on_click=lambda: hub.geohosts_update(force=True),
                                  tooltip="Скачать свежий список с GitHub")
        self.geo_list_row = Row("Список GeoHideDNS", "",
                                IconLink("external", geohosts.PROJECT_URL, "Проект GeoHideDNS на GitHub"),
                                self.geo_refresh)
        geo.add(self.geo_list_row)
        self.hosts_restore = button("Вернуть", "ghost", icon="rollback", on_click=self._restore_hosts,
                                    tooltip="Вернуть hosts из копии, сделанной перед очисткой")
        self.hosts_clear = button("Очистить", "danger", icon="trash", on_click=self._clear_hosts,
                                  tooltip="Удалить записи из hosts: только FX HUB или все")
        self.hosts_row = Row("Файл hosts", "", self.hosts_restore, self.hosts_clear)
        geo.add(self.hosts_row)
        self.add_section("Сервисы через hosts", geo)

        # --- автоматика ---
        auto = Group()
        s = hub.settings
        self.sw_update = ToggleSwitch(bool(s.get("dns_xbox_autoupdate")))
        self.sw_update.toggled.connect(lambda v: s.set("dns_xbox_autoupdate", v))
        auto.add(Row("Обновлять адреса Xbox DNS с сайта",
                     "При запуске и каждые 6 часов. Если адреса сменились — профиль обновится и применится сам",
                     self.sw_update))
        self.sw_watch = ToggleSwitch(bool(s.get("dns_watch")))
        self.sw_watch.toggled.connect(lambda v: s.set("dns_watch", v))
        auto.add(Row("Следить за доступностью",
                     "Раз в 5 минут проверять выбранный DNS и сообщить, если он перестал отвечать. "
                     "Сам ничего не переключает", self.sw_watch))
        self.add_section("Автоматика", auto)

        # --- Xbox ---
        xb = Group()
        xb.add(Row("Адреса с сайта xbox-dns.ru", "Проверить прямо сейчас и предложить обновить профиль",
                   button("Загрузить", "primary", on_click=self._fetch_xbox)))
        xb.add(Row("Канал Xbox DNS", "Там публикуют новые адреса, когда старые перестают работать",
                   button("Сайт", "ghost", icon="external", on_click=lambda: open_link(XBOX_SITE)),
                   button("Открыть в Telegram", "ghost", icon="send", on_click=lambda: open_link(XBOX_CHANNEL))))
        self.add_section("Xbox DNS", xb)
        self.body.addStretch(1)

        hub.dnsChanged.connect(self.refresh)
        self.build_rows()
        self.refresh()

    def on_show(self) -> None:
        self.hub.refresh_dns()
        self.hub.ping_dns()

    def build_rows(self) -> None:
        self.prof.clear()
        self.rows = [self.prof.add(ProfileRow(self, p)) for p in self.hub.dns.profiles()]

    def refresh(self) -> None:
        hub = self.hub
        active = hub.dns_active
        profiles = {p["id"]: p for p in hub.dns.profiles()}
        if hub.dns_busy:
            name = "Применяю…"
        else:
            name = {"auto": "Автоматически", "custom": "Свои адреса"}.get(active) or profiles.get(active, {}).get("name", "")
        self.active_lbl.setText(name)
        ipv6 = has_ipv6(hub)
        if hub.dns_adapters:
            a = hub.dns_adapters[0]
            mode = "вручную" if a.is_manual else "от роутера"
            servers = ", ".join(a.ipv4 + (a.ipv6 if a.v6net else [])) or "—"
            doh = "  ·  зашифрован (DoH)" if a.doh and a.is_manual else ""
            extra = f"  ·  ещё подключений: {len(hub.dns_adapters) - 1}" if len(hub.dns_adapters) > 1 else ""
            net = ("IPv6 в сети есть — ставлю и IPv4, и IPv6-адреса" if ipv6
                   else "IPv6 в сети нет — ставлю только IPv4-адреса")
            self.current_row.set_title(a.alias)
            self.current_row.set_sub(f'{mode}  ·  <span style="{MONO}">{servers}</span>{doh}{extra}'
                                     f'<br><span style="color:{theme.TEXT_3}">{net}</span>')
        else:
            self.current_row.set_sub("Нет активных подключений или ещё читаю…")
        self.btn_restore.setVisible(hub.dns.has_backup())
        self.btn_restore.setEnabled(not hub.dns_busy)
        for r in self.rows:
            r.update_row(r.profile["id"] == active, hub.dns_ping, hub.dns_busy, ipv6, hub.dns_plain,
                         hub.dns_ai.get(r.profile["id"]))
        self._refresh_geo()

    def _refresh_geo(self) -> None:
        hub, geo = self.hub, self.hub.geohosts
        updated, sections = geo.cached()
        self.geo_toggle.set_silent(geo.enabled)
        names = {sec.name: sec.title for sec in sections}
        chosen = [names.get(n, n) for n in geo.selected]
        if chosen:
            text = ", ".join(chosen[:4]) + (f" · ещё {len(chosen) - 4}" if len(chosen) > 4 else "")
            gone = [n for n in geo.selected if sections and n not in names]
            if gone:
                text += f'<br><span style="color:{theme.WARN}">Пропали из списка: {", ".join(gone)}</span>'
        else:
            text = "Ничего не выбрано"
        self.geo_row.set_sub(text)
        checked = float(hub.settings.get("geohosts_checked") or 0)
        if hub.geohosts_busy:
            sub = "Обновляю…"
        elif updated:
            sub = (f"Авторы обновили {updated}"
                   + (f"  ·  проверено {time.strftime('%d.%m %H:%M', time.localtime(checked))}" if checked else "")
                   + ("  ·  FX HUB сверяет каждые 6 часов" if geo.enabled else ""))
        else:
            sub = "Ещё не скачан — скачается при первом выборе сервисов"
        self.geo_list_row.set_sub(sub)
        ours, others = system.hosts_stats(geohosts.BEGIN, geohosts.END)
        if not ours and not others:
            hosts = "Записей нет — стандартный файл Windows"
        else:
            parts = []
            if ours:
                parts.append(f"{ours} от FX HUB")
            if others:
                parts.append(f'<span style="color:{theme.WARN}">{others} других</span> '
                             f'(добавлены вручную или другими программами)')
            hosts = f"Записей: {' и '.join(parts)}"
        backups = system.hosts_backups(paths.BACKUPS)
        if backups:
            when = time.strftime("%d.%m %H:%M", time.localtime(backups[0].stat().st_mtime))
            hosts += f'<br><span style="color:{theme.TEXT_3}">Есть копия до очистки от {when}</span>'
        self.hosts_row.set_sub(hosts)
        self.hosts_restore.setVisible(bool(backups))
        self.hosts_clear.setEnabled(bool(ours or others) and not hub.geohosts_busy)
        for w in (self.geo_toggle, self.geo_pick, self.geo_refresh, self.hosts_restore):
            w.setEnabled(not hub.geohosts_busy)

    def _pick_services(self) -> None:
        sections = self.hub.geohosts.cached()[1]
        if not sections:   # список ещё не скачан — скачать и открыть окно
            self.hub.toast.emit("Скачиваю список GeoHideDNS…", "info")
            self.hub.run_bg(self.hub.geohosts.download, lambda _: self._pick_services())
            return
        dlg = ServicesDialog(self, self.hub, sections, self.hub.geohosts.selected)
        accepted = dlg.exec() == QDialog.Accepted
        chosen = dlg.chosen()
        dlg.deleteLater()
        if accepted:
            # Выбрали сервисы при выключенной функции — значит, хотят ею пользоваться
            self.hub.set_geohosts(enabled=True if chosen and not self.hub.geohosts.enabled else None,
                                  services=chosen)

    def _clear_hosts(self) -> None:
        ours, others = system.hosts_stats(geohosts.BEGIN, geohosts.END)
        dlg = Dialog(self, "Удалить записи из hosts?",
                     f"Записей FX HUB: {ours}. Других записей: {others} — их добавили вручную или другие программы.\n\n"
                     "«Удалить hosts FX HUB» уберёт только записи FX HUB, а «Сервисы через hosts» выключатся.\n"
                     "«Удалить все hosts» оставит стандартный файл чистой Windows.\n\n"
                     "Прежний файл сохранится копией в data\\backups — вернуть его можно кнопкой «Вернуть».")
        dlg.setMinimumWidth(520)
        choice = []
        dlg.add_button("Отмена", "ghost", dlg.reject)
        only = dlg.add_button("Удалить hosts FX HUB", None, lambda: (choice.append(False), dlg.accept()))
        everything = dlg.add_button("Удалить все hosts", "danger", lambda: (choice.append(True), dlg.accept()))
        only.setEnabled(bool(ours))
        if not ours:
            only.setToolTip("Записей FX HUB в hosts нет")
        (only if ours else everything).setDefault(True)
        accepted = dlg.exec() == QDialog.Accepted
        dlg.deleteLater()
        if accepted and choice:
            self.hub.clear_hosts(everything=choice[0])

    def _restore_hosts(self) -> None:
        if confirm(self, "Вернуть hosts из копии?",
                   "Файл hosts станет таким, каким был перед последней очисткой. Текущее содержимое заменится.",
                   "Вернуть"):
            self.hub.restore_hosts()

    def edit(self, profile: dict | None) -> None:
        dlg = ProfileDialog(self, profile)
        if dlg.exec() == QDialog.Accepted:
            was_active = bool(profile) and profile["id"] == self.hub.dns_active
            saved = self.hub.dns.upsert_profile(dlg.profile)
            self.build_rows()
            self.refresh()
            self.hub.ping_dns()
            if was_active and confirm(self, "Применить новые адреса?",
                                      f"Профиль «{saved['name']}» сейчас активен.", "Применить", "Позже"):
                self.hub.apply_dns(saved["id"])

    def delete(self, profile: dict) -> None:
        if confirm(self, "Удалить профиль?", f"Профиль «{profile['name']}» будет удалён.", "Удалить", danger=True):
            self.hub.dns.delete_profile(profile["id"])
            self.build_rows()
            self.refresh()

    def _restore(self) -> None:
        if confirm(self, "Вернуть исходный DNS?", "Будут восстановлены настройки, которые стояли до первого "
                                                  "изменения из FX_HUB.", "Вернуть"):
            self.hub.dns_restore()

    def _fetch_xbox(self) -> None:
        self.hub.toast.emit("Загружаю xbox-dns.ru…", "info")
        self.hub.run_bg(DnsService.fetch_xbox_site, self._on_xbox)

    def _on_xbox(self, res) -> None:
        v4, v6 = res
        xbox = self.hub.dns.get_profile("xbox") or {"id": "xbox", "name": "Xbox DNS",
                                                   "doh": "https://xbox-dns.ru/dns-query",
                                                   "note": "Нейросети, игры и сервисы без VPN"}
        if set(v4) == set(xbox.get("ipv4") or []) and set(v6) == set(xbox.get("ipv6") or []):
            self.hub.toast.emit("На сайте те же адреса, что сохранены", "ok")
            return
        text = ("На сайте:\n  IPv4: " + ", ".join(v4) + "\n  IPv6: " + (", ".join(v6) or "—") +
                "\n\nСохранено сейчас:\n  IPv4: " + (", ".join(xbox.get("ipv4") or []) or "—"))
        if not confirm(self, "Новые адреса Xbox DNS", text, "Обновить профиль"):
            return
        was_active = self.hub.dns_active == "xbox"
        xbox.update({"ipv4": v4, "ipv6": v6})
        self.hub.dns.upsert_profile(xbox)
        self.build_rows()
        self.refresh()
        self.hub.ping_dns()
        if was_active and confirm(self, "Применить сейчас?", "Профиль Xbox DNS активен — применить новые адреса?",
                                  "Применить", "Позже"):
            self.hub.apply_dns("xbox")
        else:
            self.hub.toast.emit("Профиль Xbox DNS обновлён", "ok")
