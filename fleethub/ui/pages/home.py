"""Главная: статус обхода крупно, кнопка питания, Telegram, DNS и WarLink одной группой."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

from fleethub import APP_VERSION
from fleethub.services.dns import OUTAGES
from fleethub.services.zapret import strategy_label
from fleethub.ui import theme
from fleethub.ui.pages.games import warlink_status_html
from fleethub.ui.widgets import (Dialog, Group, IconLabel, NoWheelCombo, Notice, Page, PowerButton, Row, StatusDot,
                               ToggleSwitch, button, clear_layout, hbox, label, vbox)


def show_app_update(parent, hub) -> None:
    """Окно «Что нового» с кнопкой «Обновить»."""
    m = hub.app_update
    if not m:
        return
    notes = str(m.get("notes") or "Список изменений не указан.").strip()
    size = f"  ·  {int(m['size']) / 1e6:.0f} МБ" if m.get("size") else ""
    dlg = Dialog(parent, f"FLEETHUB {m['version']}",
                 f"Сейчас у вас {APP_VERSION}{size}\n\n{notes}\n\n"
                 "Настройки, списки и ключ Telegram сохранятся. Программа перезапустится "
                 "и сама включит обход, если он работал.")
    dlg.setMinimumWidth(480)
    dlg.add_button("Позже", "ghost", dlg.reject)
    dlg.add_button("Обновить", "primary", dlg.accept).setDefault(True)
    if dlg.exec() == Dialog.Accepted:
        hub.install_app_update()


def tg_status_html(hub) -> str:
    """Подпись под тумблером Telegram: что с прокси прямо сейчас."""
    s = hub.settings
    addr = f"{s.get('tg_host')}:{s.get('tg_port')}"

    def dot(color: str, text: str) -> str:
        return f'<span style="color:{color}">●</span>&nbsp; {text}'

    if not hub.tg.is_installed():
        return "Файлы прокси не найдены — нажмите «Восстановить» вверху"
    if hub.tg_busy:
        return dot(theme.WARN, "Запускаю…" if hub.tg_enabled else "Останавливаю…")
    if hub.tg_running:
        return dot(theme.OK, f"Работает · {addr}")
    if not hub.tg_enabled:
        return f"Выключен · {addr}"
    if hub.tg_error:
        return dot(theme.ERR, f"Не запустился: {hub.tg_error}")
    return f"Включится вместе с обходом · {addr}"


def uptime(since: float | None) -> str:
    if not since:
        return ""
    minutes = int((time.time() - since) // 60)
    if minutes < 1:
        return "только что"
    if minutes < 60:
        return f"{minutes} мин"
    return f"{minutes // 60} ч {minutes % 60:02d} мин"


class HomePage(Page):
    def __init__(self, hub, go_to):
        super().__init__("", "")
        self.hub = hub
        self.go_to = go_to

        self.notice = Notice("warn")
        self.update_notice = Notice("info")
        self.body.addWidget(self.notice)
        self.body.addWidget(self.update_notice)

        # --- герой: статус обхода ---
        hero = QFrame()
        hero.setObjectName("Hero")
        hl = QHBoxLayout(hero)
        hl.setContentsMargins(28, 22, 16, 20)
        hl.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(0)
        left.addWidget(label("Обход блокировок", "section"))
        left.addSpacing(10)
        self.dot = StatusDot(9)
        self.headline = label("", "hero")
        left.addLayout(hbox(self.dot, self.headline, None, spacing=8))
        left.addSpacing(4)
        self.meta = label("", "metric")
        self.meta.setStyleSheet(f"color: {theme.TEXT_2};")
        left.addWidget(self.meta)
        left.addStretch(1)
        left.addSpacing(18)
        self.combo = NoWheelCombo()
        self.combo.setMinimumWidth(190)
        self.combo.activated.connect(self._on_combo)
        self.check_btn = button("Проверить доступ", "ghost", icon="activity", on_click=self._quick_check)
        left.addLayout(hbox(label("Стратегия", "muted"), self.combo, 6, self.check_btn, None, spacing=10))
        self.checks = QHBoxLayout()
        self.checks.setSpacing(14)
        self.checks_row = QFrame()
        self.checks_row.setLayout(self.checks)
        self.checks.setContentsMargins(0, 10, 0, 0)
        self.checks_row.hide()
        left.addWidget(self.checks_row)
        hl.addLayout(left, 1)
        self.power = PowerButton(124)
        self.power.clicked.connect(self.hub.toggle_zapret)
        hl.addWidget(self.power, 0, Qt.AlignVCenter)
        self.body.addWidget(hero)

        # --- сервисы ---
        services = Group()
        self.tg_toggle = ToggleSwitch()
        self.tg_toggle.clicked.connect(lambda checked: self.hub.set_tg_enabled(checked))
        self.tg_row = Row("Telegram-прокси", "", button("Подключить", "ghost", icon="send", on_click=self._tg_connect,
                                                         tooltip="Откроет Telegram и предложит добавить прокси"),
                          button("", "icon", icon="copy", on_click=self._tg_copy, tooltip="Скопировать ссылку"),
                          self.tg_toggle, icon="send")
        services.add(self.tg_row)
        self.dns_combo = NoWheelCombo()
        self.dns_combo.setMinimumWidth(200)
        self.dns_combo.activated.connect(self._dns_selected)
        self.dns_row = Row("DNS", "", self.dns_combo, icon="globe")
        services.add(self.dns_row)
        self.wl_button = button("Открыть", "ghost", icon="play", on_click=self._warlink_action)
        self.wl_row = Row("WarLink", "", self.wl_button, icon="gamepad")
        services.add(self.wl_row)
        self.add_section("Сервисы", services)
        self.body.addStretch(1)

        self._clock = QTimer(self)
        self._clock.setInterval(30_000)
        self._clock.timeout.connect(self._update_meta)
        self._clock.start()

        self._progress_text = ""
        hub.testProgress.connect(self._on_test)
        hub.zapretChanged.connect(self.refresh)
        hub.tgChanged.connect(self.refresh_tg)
        hub.dnsChanged.connect(self.refresh_dns)
        hub.conflictsChanged.connect(self.refresh_notices)
        hub.updatesChanged.connect(self.refresh_notices)
        hub.warlinkChanged.connect(self.refresh_warlink)
        hub.updatesChanged.connect(self.refresh_warlink)
        self.refresh()
        self.refresh_tg()
        self.refresh_dns()
        self.refresh_warlink()

    # ---------- обход ----------

    def refresh(self) -> None:
        hub = self.hub
        installed = hub.zapret.is_installed()
        self.power.setEnabled(installed and not hub.test_running)
        if hub.zapret_busy or hub.test_running:
            self.power.set_state("busy")
            self.dot.set_state(theme.WARN, pulse=True)
            self.headline.setText({"check": "Проверяю стратегию", "pick": "Подбираю стратегию"}
                                  .get(hub.autopick_stage, "Секунду…"))
        elif hub.zapret_running:
            self.power.set_state("on")
            self.dot.set_state(theme.accent, pulse=True)
            self.headline.setText("Работает")
        elif hub.zapret_paused:
            self.power.set_state("off")
            self.dot.set_state(theme.WARN)
            self.headline.setText("На паузе")
        else:
            self.power.set_state("off")
            self.dot.set_state(theme.TEXT_3)
            self.headline.setText("Выключен" if installed else "Нет файлов обхода")
        self._update_meta()

        names = hub.zapret.strategies()
        favs = set(hub.settings.get("zapret_favorites") or [])
        results = hub.settings.get("zapret_test_results") or {}
        ordered = [n for n in names if n in favs] + [n for n in names if n not in favs]
        self.combo.blockSignals(True)
        self.combo.clear()
        for n in ordered:
            text = strategy_label(n) + ("  ★" if n in favs else "")
            r = results.get(n)
            if r and r.get("total"):
                text += f"    {r['ok']}/{r['total']}" + (f" · {r['ms']} мс" if r.get("ms") else "")
            self.combo.addItem(text, n)
        idx = self.combo.findData(hub.strategy)
        if idx >= 0:
            self.combo.setCurrentIndex(idx)
        self.combo.setEnabled(bool(names) and not hub.zapret_busy and not hub.test_running)
        self.combo.blockSignals(False)
        self.check_btn.setEnabled(installed and not hub.test_running)
        self.refresh_notices()

    def _on_test(self, info: dict) -> None:
        if info.get("stage") == "run":
            self._progress_text = (f"Пробую {strategy_label(info['name'])}  ·  "
                                   f"{info['index'] + 1} из {info['total']}")
        elif info.get("stage") == "done":
            self._progress_text = ""
        self._update_meta()

    def _update_meta(self) -> None:
        hub = self.hub
        if not hub.zapret.is_installed():
            self.meta.setText("Нажмите «Восстановить» вверху")
            return
        if hub.test_running and self._progress_text:
            self.meta.setText(self._progress_text)
            return
        if hub.autopick_stage == "check":
            self.meta.setText(f"{strategy_label(hub.strategy)}  ·  жду интернет и проверяю сайты")
            return
        if hub.zapret_paused:
            self.meta.setText("Пока открыт WarLink  ·  включится сам, когда закроете его")
            return
        if hub.warlink_running and not hub.zapret_running and not hub.zapret_busy:
            self.meta.setText("Открыт WarLink  ·  нажмите, чтобы обход включился после него")
            return
        parts = [strategy_label(hub.strategy), f"Flowseal {hub.zapret.version()}"]
        if hub.zapret_running and hub.zapret_since:
            parts.append(f"в работе {uptime(hub.zapret_since)}")
        elif not hub.zapret_running and not hub.zapret_busy:
            parts = ["Нажмите на кнопку, чтобы включить"]
        self.meta.setText("  ·  ".join(parts))

    def _on_combo(self, index: int) -> None:
        name = self.combo.itemData(index)
        if name and name != self.hub.strategy:
            self.hub.select_strategy(name)

    def _quick_check(self) -> None:
        self.check_btn.setEnabled(False)
        self.check_btn.setText("Проверяю…")
        self.hub.quick_check(self._show_checks)

    def _show_checks(self, result) -> None:
        self.check_btn.setEnabled(True)
        self.check_btn.setText("Проверить доступ")
        clear_layout(self.checks)
        for group, (ok, total) in result.groups.items():
            color = theme.OK if ok == total else theme.WARN if ok else theme.ERR
            icon = IconLabel("check" if ok == total else "x" if not ok else "alert", color, 13)
            text = label(group, "sub")
            item = hbox(icon, text, spacing=5)
            self.checks.addLayout(item)
            text.setToolTip(f"{ok} из {total} проверок")
        self.checks.addStretch(1)
        self.checks_row.show()

    # ---------- Telegram ----------

    def refresh_tg(self) -> None:
        hub = self.hub
        self.tg_toggle.set_silent(hub.tg_enabled)
        self.tg_toggle.setEnabled(hub.tg.is_installed())
        self.tg_row.set_sub(tg_status_html(hub))

    def _tg_connect(self) -> None:
        QDesktopServices.openUrl(QUrl(self.hub.tg.link()))

    def _tg_copy(self) -> None:
        QGuiApplication.clipboard().setText(self.hub.tg.link())
        self.hub.toast.emit("Ссылка для Telegram скопирована", "ok")

    # ---------- WarLink ----------

    def refresh_warlink(self) -> None:
        hub = self.hub
        installed = hub.warlink.is_installed()
        self.wl_row.set_sub(warlink_status_html(hub))
        self.wl_button.setText("Показать" if hub.warlink_running else "Открыть" if installed else "Подробнее")
        self.wl_button.setEnabled("warlink" not in hub.download)

    def _warlink_action(self) -> None:
        # Не установлен — сначала страница «Игры»: там видно, что это и откуда скачается
        if self.hub.warlink.is_installed():
            self.hub.launch_warlink()
        else:
            self.go_to("games")

    # ---------- DNS ----------

    def refresh_dns(self) -> None:
        hub = self.hub
        profiles = hub.dns.profiles()
        active = hub.dns_active
        adapters = hub.dns_adapters
        servers = ", ".join(adapters[0].ipv4[:2]) if adapters and adapters[0].ipv4 else ""
        if servers and adapters[0].doh:
            servers += "  ·  DoH"
        if hub.dns_busy:
            self.dns_row.set_sub("Применяю…")
        else:
            self.dns_row.set_sub(servers or "Читаю настройки сети…")
        self.dns_combo.blockSignals(True)
        self.dns_combo.clear()
        if active == "custom":
            self.dns_combo.addItem("Свои адреса", "custom")
        for p in profiles:
            self.dns_combo.addItem(p["name"] + (" · недоступен" if p["id"] in OUTAGES else ""), p["id"])
        self.dns_combo.addItem("Автоматически", "auto")
        self.dns_combo.setCurrentIndex(max(self.dns_combo.findData(active), 0))
        self.dns_combo.setEnabled(not hub.dns_busy)
        self.dns_combo.blockSignals(False)

    def _dns_selected(self, index: int) -> None:
        pid = self.dns_combo.itemData(index)
        if pid == self.hub.dns_active or pid == "custom":
            return
        if pid == "auto":
            self.hub.dns_auto()
        else:
            self.hub.apply_dns(pid)

    # ---------- плашки ----------

    def refresh_notices(self) -> None:
        hub = self.hub
        if hub.components_missing():
            # Компоненты вшиты в программу и разворачиваются сами — пропасть они могут,
            # только если их удалил антивирус
            self.notice.show_message(
                "Не найдены файлы обхода — похоже, их удалил антивирус. Добавьте папку FLEETHUB "
                "в исключения антивируса и нажмите «Восстановить».",
                button("Восстановить", "primary", on_click=hub.restore_components))
        elif hub.conflicts:
            what = ", ".join(hub.conflicts)
            self.notice.show_message(
                f"Запущен {what}. Одновременно может работать только один обход.",
                button("Остановить", "danger", on_click=hub.stop_conflicts))
        else:
            self.notice.hide()
        news = []
        if hub.update_available("zapret"):
            news.append(f"стратегии Flowseal {hub.latest['zapret']}")
        if hub.update_available("tg"):
            news.append(f"TG WS Proxy {hub.latest['tg']}")
        if "app" in hub.download:                       # идёт скачивание новой версии программы
            v = hub.download["app"]
            pct = f" {int(v * 100)}%" if v >= 0 else ""
            self.update_notice.show_message(f"Скачиваю FLEETHUB {hub.app_update['version']}…{pct}")
        elif hub.app_update:                            # новая версия программы — важнее компонентов
            self.update_notice.show_message(
                f"Доступна новая версия FLEETHUB <b>{hub.app_update['version']}</b>",
                button("Что нового", "ghost", on_click=lambda: show_app_update(self, hub)),
                button("Обновить", "primary", on_click=hub.install_app_update))
        elif "zapret" in hub.download or "tg" in hub.download:
            self.update_notice.show_message("Обновляю компоненты…")
        elif news and hub.zapret.is_installed():
            target = "strategies" if hub.update_available("zapret") else "telegram"
            self.update_notice.show_message("Доступно обновление: " + ", ".join(news),
                                            button("Подробнее", "ghost", on_click=lambda: self.go_to(target)),
                                            button("Обновить", "primary", on_click=self._update_components))
        else:
            self.update_notice.hide()

    def _update_components(self) -> None:
        """Ручное обновление с главной: всё, для чего вышли новые версии."""
        if self.hub.update_available("zapret"):
            self.hub.update_zapret()
        if self.hub.update_available("tg"):
            self.hub.update_tg()
