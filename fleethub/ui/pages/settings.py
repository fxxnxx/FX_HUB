"""Настройки: запуск, поведение окна, цвет акцента, данные."""
from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QLabel, QWidget

from fleethub import APP_TITLE, APP_VERSION, DISCORD_URL, SITE_LABEL, SITE_URL, UPDATE_REPO, paths, system
from fleethub.services import autostart, selfupdate
from fleethub.ui import icons, theme
from fleethub.ui.pages.home import show_app_update
from fleethub.ui.widgets import Group, Page, Row, ToggleSwitch, button, hbox


def _open(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


class Swatch(QAbstractButton):
    """Кружок цвета акцента; выбранный обведён тонким кольцом."""

    def __init__(self, color: str, name: str):
        super().__init__()
        self.color = color
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(name)
        self.setFixedSize(26, 26)

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        if self.isChecked() or self.underMouse():
            ring = QColor(theme.TEXT if self.isChecked() else theme.TEXT_3)
            p.setPen(QPen(ring, 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(r.adjusted(1, 1, -1, -1))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.color))
        p.drawEllipse(r.adjusted(5, 5, -5, -5))

    def sizeHint(self):
        return QSize(26, 26)


class SettingsPage(Page):
    def __init__(self, hub, on_accent, on_festive):
        super().__init__("Настройки", "")
        self.hub = hub
        self.on_accent = on_accent
        self.on_festive = on_festive
        s = hub.settings

        # --- запуск ---
        run = Group()
        self.autostart = ToggleSwitch(bool(s.get("autostart_windows")))
        self.autostart.toggled.connect(self._set_autostart)
        run.add(Row("Запускать вместе с Windows",
                    "С правами администратора, без окна UAC — через Планировщик задач. Сразу сворачивается в трей",
                    self.autostart))
        self.switches: dict[str, ToggleSwitch] = {}
        for key, title, hint in (
            ("launch_zapret", "Включать обход при запуске",
             "С последней выбранной стратегией. Telegram-прокси включится вместе с ним, если он включён"),
            ("autopick_on_start", "Проверять стратегию при запуске",
             "Через пару секунд после включения проверит сайты. Если стратегия справляется плохо — "
             "переберёт все и включит самую быструю из рабочих"),
        ):
            sw = ToggleSwitch(bool(s.get(key)))
            sw.toggled.connect(lambda v, k=key: self._set_flag(k, v))
            run.add(Row(title, hint, sw))
            self.switches[key] = sw
        self.add_section("Запуск", run)

        window = Group()
        for key, title, hint in (
            ("start_minimized", "Открываться свёрнутым", "При ручном запуске — сразу в трей, без окна"),
            ("close_to_tray", "Крестик сворачивает в трей", "Иначе крестик закрывает программу и выключает обход"),
            ("components_autoupdate", "Обновлять стратегии и прокси автоматически",
             "Выключено — программа только сообщает о новых версиях Flowseal и TG WS Proxy, а обновляете вы "
             "кнопкой. Включено — ставит их сама. Проверка при запуске и каждые 6 часов"),
        ):
            sw = ToggleSwitch(bool(s.get(key)))
            sw.toggled.connect(lambda v, k=key: s.set(k, v))
            window.add(Row(title, hint, sw))
        self.add_section("Поведение", window)
        self._sync_dependent()

        # --- вид ---
        look = Group()
        swatches = QWidget()
        sl = hbox(spacing=4)
        swatches.setLayout(sl)
        group = QButtonGroup(self)
        current = s.get("accent") if s.get("accent") in theme.ACCENTS else theme.DEFAULT_ACCENT
        for key, (name, color) in theme.ACCENTS.items():
            sw = Swatch(color, name)
            sw.setChecked(key == current)
            sw.clicked.connect(lambda _=False, k=key: self._set_accent(k))
            group.addButton(sw)
            sl.addWidget(sw)
        self.accent_row = look.add(Row("Цвет акцента", theme.ACCENTS[current][0], swatches))
        self.festive = ToggleSwitch(bool(s.get("new_year_effects")))
        self.festive.toggled.connect(self._set_festive)
        look.add(Row("Новогоднее оформление", "Падающий снег поверх окна", self.festive))
        self.add_section("Оформление", look)

        # --- данные ---
        data = Group()
        data.add(Row("Папка данных", f'<span style="font-family: Cascadia Mono, Consolas; font-size: 12px">{paths.DATA}</span>',
                     button("Открыть", "ghost", icon="folder", on_click=lambda: system.open_path(paths.DATA))))
        self.add_section("Данные", data)

        # --- о программе ---
        about = Group()
        self.about_logo = QLabel()
        self.about_logo.setPixmap(icons.logo_pixmap(theme.accent, 13))
        about.add(Row(APP_TITLE, f"Версия {APP_VERSION}", self.about_logo, min_height=58))
        self.btn_app_check = button("Проверить", "ghost", icon="refresh",
                                    on_click=lambda: hub.check_app_update(silent=False))
        self.btn_app_update = button("Обновить", "primary", on_click=lambda: show_app_update(self, hub))
        self.app_update_row = Row("Обновления программы", "", self.btn_app_check, self.btn_app_update)
        about.add(self.app_update_row)
        hub.updatesChanged.connect(self.refresh_app_update)
        self.refresh_app_update()
        about.add(Row("Сайт", SITE_LABEL,
                      button("Открыть", "ghost", icon="external", on_click=lambda: _open(SITE_URL))))
        about.add(Row("Связь с автором", "Вопросы, ошибки и идеи — в Discord",
                      button("Написать", "ghost", icon="discord", on_click=lambda: _open(DISCORD_URL))))
        about.add(Row("Сторонние компоненты",
                      "zapret — Flowseal и bol-van, WinDivert — basil00, TG WS Proxy — Flowseal, "
                      "WarLink — Max Alekseyev, список GeoHideDNS — Internet-Helper, Qt, шрифт Inter, иконки Feather",
                      button("Лицензии", "ghost", icon="file",
                             on_click=lambda: system.open_path(paths.ASSETS / "licenses" / "THIRD_PARTY.txt"))))
        self.add_section("О программе", about)
        self.body.addStretch(1)

    def refresh_app_update(self) -> None:
        hub = self.hub
        m = hub.app_update
        if "app" in hub.download:
            v = hub.download["app"]
            sub = f"Скачиваю {m['version'] if m else ''}…" + (f" {int(v * 100)}%" if v >= 0 else "")
        elif m:
            sub = f"Доступна версия <b>{m['version']}</b>"
        elif not selfupdate.supported():
            sub = "Работают только в собранной версии программы"
        else:
            sub = f"Приходят с GitHub ({UPDATE_REPO}). Программа проверяет их сама при запуске и раз в 6 часов"
        self.app_update_row.set_sub(sub)
        self.btn_app_update.setVisible(bool(m) and "app" not in hub.download)
        if m:
            self.btn_app_update.setText(f"Обновить до {m['version']}")

    def _set_flag(self, key: str, value: bool) -> None:
        self.hub.settings.set(key, value)
        self._sync_dependent()

    def _sync_dependent(self) -> None:
        # «Проверять стратегию» имеет смысл, только если обход включается при запуске
        self.switches["autopick_on_start"].setEnabled(bool(self.hub.settings.get("launch_zapret")))

    def _set_autostart(self, on: bool) -> None:
        def work():
            autostart.enable() if on else autostart.disable()
            return on

        def done(v):
            s = self.hub.settings
            s.set("autostart_windows", v)
            if v and not s.get("launch_zapret"):
                # Автозапуск нужен, чтобы всё само работало: включаем обход при запуске
                s.set("launch_zapret", True)
                self.switches["launch_zapret"].set_silent(True)
                self._sync_dependent()
            if v:
                tg = " и Telegram-прокси" if s.get("tg_enabled") else ""
                self.hub.toast.emit(f"Автозапуск включён: при входе в Windows включится обход{tg}", "ok")
            else:
                self.hub.toast.emit("Автозапуск выключен", "ok")

        def fail(e):
            self.autostart.set_silent(not on)
            self.hub.toast.emit(f"Автозапуск: {e}", "error")
        self.hub.run_bg(work, done, fail)

    def on_show(self) -> None:
        # Сверяем переключатель с реальной задачей в Планировщике
        def done(actual: bool):
            if actual != self.autostart.isChecked():
                self.autostart.set_silent(actual)
                self.hub.settings.set("autostart_windows", actual)
        self.hub.run_bg(autostart.is_enabled, done, lambda e: None)

    def _set_festive(self, enabled: bool) -> None:
        self.hub.settings.set("new_year_effects", enabled)
        self.on_festive(enabled)

    def _set_accent(self, key: str) -> None:
        self.hub.settings.set("accent", key)
        self.accent_row.set_sub(theme.ACCENTS[key][0])
        self.on_accent(key)
        self.about_logo.setPixmap(icons.logo_pixmap(theme.accent, 13))
