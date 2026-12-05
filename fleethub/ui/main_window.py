"""Главное окно: боковое меню, страницы, трей."""
from __future__ import annotations

import ctypes

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent, QColor, QDesktopServices, QFont, QIcon
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QPushButton,
                               QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

from fleethub import APP_NAME, APP_TITLE, APP_VERSION, DISCORD_URL, SITE_LABEL, SITE_URL
from fleethub.log import log
from fleethub.services.dns import OUTAGES
from fleethub.services.zapret import strategy_label
from fleethub.ui import icons, theme
from fleethub.ui.festive import FestiveOverlay
from fleethub.ui.pages.dns import DnsPage
from fleethub.ui.pages.games import GamesPage
from fleethub.ui.pages.home import HomePage
from fleethub.ui.pages.lists import ListsPage
from fleethub.ui.pages.logs import LogsPage
from fleethub.ui.pages.settings import SettingsPage
from fleethub.ui.pages.strategies import StrategiesPage
from fleethub.ui.pages.telegram import TelegramPage
from fleethub.ui.widgets import Dialog, Hairline, IconLink, StatusDot, Toast, badge_label, label

NAV_MAIN = [
    ("home", "Главная", "home"),
    ("strategies", "Стратегии", "zap"),
    ("telegram", "Telegram", "send"),
    ("dns", "DNS", "globe"),
    ("games", "Игры", "gamepad"),
    ("lists", "Списки", "list"),
]
BETA = {"games"}               # разделы с плашкой «бета»
NAV_BOTTOM = [
    ("settings", "Настройки", "sliders"),
    ("logs", "Логи", "file"),
]
SIDEBAR_WIDTH = 208


def dark_title_bar(widget: QWidget) -> None:
    """Тёмный заголовок окна Windows 11 в цвет фона."""
    try:
        hwnd = int(widget.winId())
        dwm = ctypes.windll.dwmapi

        def colorref(hex_color: str) -> ctypes.c_int:
            c = QColor(hex_color)
            return ctypes.c_int(c.red() | (c.green() << 8) | (c.blue() << 16))

        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(ctypes.c_int(1)), 4)      # тёмный режим
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(colorref(theme.SIDEBAR)), 4)  # цвет заголовка
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(colorref(theme.HAIRLINE)), 4)  # рамка
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(colorref(theme.TEXT_2)), 4)   # текст заголовка
    except (OSError, AttributeError):
        pass


class MainWindow(QMainWindow):
    def __init__(self, hub):
        super().__init__()
        self.hub = hub
        self._quitting = False
        self.content_offset = SIDEBAR_WIDTH
        self.setWindowTitle(APP_TITLE)
        self.resize(1060, 720)
        self.setMinimumSize(900, 600)

        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # --- боковое меню ---
        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(SIDEBAR_WIDTH)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(12, 16, 12, 14)
        sl.setSpacing(2)
        # логотип (клик — сайт автора) и название программы
        self.logo = QPushButton()
        self.logo.setProperty("kind", "link")
        self.logo.setCursor(Qt.PointingHandCursor)
        self.logo.setToolTip(SITE_LABEL)
        self.logo.setIconSize(QSize(round(15 * icons.LOGO_RATIO), 15))
        self.logo.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SITE_URL)))
        name = QLabel(f"{APP_TITLE}  ·  {APP_VERSION}")
        name.setFont(theme.font(11, QFont.DemiBold, tracking=1.4))
        name.setStyleSheet(f"color: {theme.TEXT_3};")
        brand = QVBoxLayout()
        brand.setContentsMargins(8, 2, 0, 0)
        brand.setSpacing(9)
        brand.addWidget(self.logo, 0, Qt.AlignLeft)
        brand.addWidget(name)
        sl.addLayout(brand)
        sl.addSpacing(22)

        self.stack = QStackedWidget()
        self.pages = {
            "home": HomePage(hub, self.go_to),
            "strategies": StrategiesPage(hub),
            "telegram": TelegramPage(hub),
            "dns": DnsPage(hub),
            "games": GamesPage(hub),
            "lists": ListsPage(hub),
            "settings": SettingsPage(hub, self.set_accent, self.set_festive),
            "logs": LogsPage(hub),
        }
        self.nav: dict[str, QPushButton] = {}
        for key, title, icon_name in NAV_MAIN:
            sl.addWidget(self._nav_button(key, title, icon_name))
        sl.addStretch(1)

        # статус сервисов
        self.status: dict[str, tuple[StatusDot, QLabel]] = {}
        self.status_rows: dict[str, QWidget] = {}
        for key, title in (("zapret", "Обход"), ("tg", "Telegram"), ("dns", "DNS"), ("warlink", "WarLink")):
            dot = StatusDot(6)
            value = label("", "faint")
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            holder = QWidget()          # строку WarLink прячем, пока он не установлен
            row = QHBoxLayout(holder)
            row.setContentsMargins(6, 0, 4, 2)
            row.setSpacing(6)
            row.addWidget(dot)
            row.addWidget(label(title, "sub"))
            row.addStretch(1)
            row.addWidget(value)
            sl.addWidget(holder)
            self.status[key] = (dot, value)
            self.status_rows[key] = holder
        sl.addSpacing(10)
        sl.addWidget(Hairline())
        sl.addSpacing(8)
        for key, title, icon_name in NAV_BOTTOM:
            sl.addWidget(self._nav_button(key, title, icon_name))
        # сайт и Discord автора — иконками внизу панели
        sl.addSpacing(8)
        links = QHBoxLayout()
        links.setContentsMargins(3, 0, 0, 0)
        links.setSpacing(2)
        links.addWidget(IconLink("globe", SITE_URL, f"Сайт — {SITE_LABEL}"))
        links.addWidget(IconLink("discord", DISCORD_URL, "Discord — связь с автором"))
        links.addStretch(1)
        sl.addLayout(links)
        for page in self.pages.values():
            self.stack.addWidget(page)

        lay.addWidget(side)
        lay.addWidget(self.stack, 1)
        self.festive = FestiveOverlay(root)
        self.festive.setGeometry(root.rect())
        self.festive.set_enabled(self.hub.settings.get("new_year_effects"))
        self.festive.raise_()
        self.toast = Toast(self)
        hub.toast.connect(self.toast.show_toast)
        hub.notify.connect(self._on_notify)
        hub.quitRequested.connect(self.quit)
        hub.conflict.connect(self._on_conflict)
        for sig in (hub.zapretChanged, hub.tgChanged, hub.dnsChanged, hub.warlinkChanged):
            sig.connect(self.refresh_status)

        self._build_tray()
        self.apply_accent_visuals()
        self.go_to("home")
        self.refresh_status()

    def _nav_button(self, key: str, title: str, icon_name: str) -> QPushButton:
        b = QPushButton("  " + title)
        b.setObjectName("Nav")
        b.setCheckable(True)
        b.setCursor(Qt.PointingHandCursor)
        b.setIconSize(QSize(16, 16))
        b.setProperty("icon_name", icon_name)
        b.clicked.connect(lambda _=False, k=key: self.go_to(k))
        if key in BETA:
            lay = QHBoxLayout(b)
            lay.setContentsMargins(0, 0, 10, 0)
            lay.addStretch(1)
            badge = badge_label("бета")
            badge.setAttribute(Qt.WA_TransparentForMouseEvents)
            lay.addWidget(badge)
        self.nav[key] = b
        return b

    # ---------- навигация ----------

    def go_to(self, key: str) -> None:
        current = self.stack.currentWidget()
        if current is not self.pages[key] and hasattr(current, "on_hide"):
            current.on_hide()
        self.stack.setCurrentWidget(self.pages[key])
        for k, b in self.nav.items():
            b.setChecked(k == key)
        self._paint_nav_icons()
        self.pages[key].on_show()

    def _paint_nav_icons(self) -> None:
        for b in self.nav.values():
            b.setIcon(icons.icon(b.property("icon_name"), theme.TEXT if b.isChecked() else theme.TEXT_3, 16))

    # ---------- статус ----------

    def refresh_status(self) -> None:
        hub = self.hub
        if hub.zapret_busy or hub.test_running:
            z = (theme.WARN, "запуск…", False)
        elif hub.zapret_running:
            z = (theme.accent, strategy_label(hub.strategy), True)
        elif hub.zapret_paused:
            z = (theme.WARN, "пауза", False)
        else:
            z = (theme.TEXT_3, "выкл", False)
        if hub.tg_busy:
            t = (theme.WARN, "запуск…", False)
        elif hub.tg_running:
            t = (theme.OK, "вкл", False)
        elif hub.tg_enabled:
            t = (theme.TEXT_3, "с обходом", False)
        else:
            t = (theme.TEXT_3, "выкл", False)
        profile = hub.dns.get_profile(hub.dns_active)
        d = (theme.OK, profile["name"], False) if profile else \
            (theme.TEXT_3, "авто" if hub.dns_active == "auto" else "свои", False)
        if hub.warlink_running and hub.warlink_tunnel:
            w = (theme.accent, "туннель", True)
        elif hub.warlink_running:
            w = (theme.OK, "открыт", False)
        else:
            w = (theme.TEXT_3, "закрыт", False)
        for key, (color, text, pulse) in (("zapret", z), ("tg", t), ("dns", d), ("warlink", w)):
            dot, value = self.status[key]
            dot.set_state(color, pulse)
            value.setText(text)
        self.status_rows["warlink"].setVisible(hub.warlink.is_installed() or hub.warlink_running)
        self._update_tray()

    # ---------- цвет ----------

    def set_festive(self, enabled: bool) -> None:
        self.festive.set_enabled(enabled)

    def set_accent(self, key: str) -> None:
        theme.apply(QApplication.instance(), key)
        self.apply_accent_visuals()
        self.hub.zapretChanged.emit()
        self.hub.tgChanged.emit()
        for page in self.pages.values():
            page.viewport().update()

    def apply_accent_visuals(self) -> None:
        # логотип в панели и значок окна — цвета акцента
        self.logo.setIcon(QIcon(icons.logo_pixmap(theme.accent, 15)))
        self.setWindowIcon(icons.app_icon(theme.accent))
        self._paint_nav_icons()
        self._update_tray()

    # ---------- трей ----------

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self)
        self.tray.activated.connect(self._on_tray)
        menu = QMenu()
        menu.addAction("Открыть FLEETHUB", self.show_window)
        menu.addSeparator()
        self.act_zapret = QAction("Обход", menu, checkable=True)
        self.act_zapret.triggered.connect(lambda: self.hub.toggle_zapret())
        self.act_tg = QAction("Telegram-прокси", menu, checkable=True)
        self.act_tg.triggered.connect(lambda checked: self.hub.set_tg_enabled(checked))
        menu.addAction(self.act_zapret)
        menu.addAction(self.act_tg)
        self.dns_menu = menu.addMenu("DNS")
        self.dns_menu.aboutToShow.connect(self._fill_dns_menu)
        self.act_warlink = menu.addAction("Открыть WarLink", self.hub.launch_warlink)
        menu.addSeparator()
        menu.addAction(SITE_LABEL, lambda: QDesktopServices.openUrl(QUrl(SITE_URL)))
        menu.addAction("Написать в Discord", lambda: QDesktopServices.openUrl(QUrl(DISCORD_URL)))
        menu.addSeparator()
        menu.addAction("Выход", self.quit)
        self.tray.setContextMenu(menu)
        self.tray_menu = menu
        self.tray.show()

    def _fill_dns_menu(self) -> None:
        self.dns_menu.clear()
        group = QActionGroup(self.dns_menu)
        for p in self.hub.dns.profiles():
            a = QAction(p["name"] + (" · недоступен" if p["id"] in OUTAGES else ""), self.dns_menu, checkable=True)
            a.setChecked(p["id"] == self.hub.dns_active)
            a.triggered.connect(lambda _=False, pid=p["id"]: self.hub.apply_dns(pid))
            group.addAction(a)
            self.dns_menu.addAction(a)
        self.dns_menu.addSeparator()
        a = QAction("Автоматически", self.dns_menu, checkable=True)
        a.setChecked(self.hub.dns_active == "auto")
        a.triggered.connect(self.hub.dns_auto)
        group.addAction(a)
        self.dns_menu.addAction(a)

    def _update_tray(self) -> None:
        if not hasattr(self, "tray"):
            return
        hub = self.hub
        self.tray.setIcon(icons.app_icon(theme.accent, dim=not hub.zapret_running))
        zapret = (strategy_label(hub.strategy) if hub.zapret_running else
                  "на паузе, пока открыт WarLink" if hub.zapret_paused else "выключен")
        parts = ["Обход: " + zapret, "Telegram: " + ("включён" if hub.tg_running else "выключен")]
        if hub.warlink_running:
            parts.append("WarLink: " + ("туннель подключён" if hub.warlink_tunnel else "открыт"))
        self.act_warlink.setVisible(hub.warlink.is_installed())
        self.tray.setToolTip(f"{APP_TITLE}\n" + "\n".join(parts))
        self.act_zapret.setChecked(hub.zapret_running)
        self.act_tg.setChecked(hub.tg_enabled)

    def _on_tray(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    def show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ---------- окно ----------

    def showEvent(self, e):
        super().showEvent(e)
        dark_title_bar(self)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.festive.setGeometry(self.centralWidget().rect())
        if self.toast.isVisible():
            self.toast.reposition()

    def closeEvent(self, e: QCloseEvent) -> None:
        if not self._quitting and self.hub.settings.get("close_to_tray"):
            e.ignore()
            self.hide()
            if not self.hub.settings.get("tray_hint_shown"):
                self.tray.showMessage(APP_NAME, "FLEETHUB продолжает работать в трее. Выход — через меню значка.",
                                      icons.app_icon(theme.accent), 4000)
                self.hub.settings.set("tray_hint_shown", True)
            return
        self._quitting = True
        e.accept()
        QApplication.instance().quit()

    def quit(self) -> None:
        self._quitting = True
        self.tray.hide()
        self.close()
        QApplication.instance().quit()

    def _on_notify(self, text: str, kind: str) -> None:
        """Фоновое событие: окно открыто — плашка внутри, свёрнуто — уведомление Windows."""
        log.info("Уведомление: %s", text)
        if self.isVisible() and not self.isMinimized():
            self.toast.show_toast(text, kind)
        else:
            icon = {"warn": QSystemTrayIcon.Warning, "error": QSystemTrayIcon.Critical}.get(
                kind, QSystemTrayIcon.Information)
            self.tray.showMessage(APP_NAME, text, icon, 6000)

    def _on_conflict(self, items: list, retry) -> None:
        dlg = Dialog(self, "Уже работает другой обход",
                     "Сейчас запущен " + ", ".join(items) + ". Одновременно может работать только один обход — "
                     "остановить его и включить FLEETHUB?")
        dlg.add_button("Отмена", "ghost", dlg.reject)
        dlg.add_button("Остановить и включить", "primary", dlg.accept).setDefault(True)
        if dlg.exec() == Dialog.Accepted:
            retry()
