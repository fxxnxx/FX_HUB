"""Telegram: включение прокси, подключение клиента, параметры и обновление."""
from __future__ import annotations

import os
import re

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QLineEdit, QProgressBar, QSpinBox

from fleethub.ui import theme
from fleethub.ui.pages.home import tg_status_html
from fleethub.ui.versions import choose_version
from fleethub.ui.widgets import (Group, Notice, Page, Row, ToggleSwitch, button, confirm, hbox, set_prop)

DC_RE = re.compile(r"^\d+:\d{1,3}(\.\d{1,3}){3}$")


class TelegramPage(Page):
    def __init__(self, hub):
        super().__init__("Telegram", "Локальный прокси, через который Telegram работает без VPN. "
                                     "Включите тумблер — прокси будет работать вместе с обходом. "
                                     "Один раз нажмите «Подключить», чтобы добавить его в Telegram.")
        self.hub = hub
        self.notice = Notice("warn")
        self.body.addWidget(self.notice)

        # --- версия ---
        ver = Group()
        self.btn_update = button("Обновить", "primary", on_click=hub.update_tg)
        self.btn_rollback = button("Откатить", "ghost", icon="rollback",
                                   on_click=lambda: choose_version(self, hub, "tg"),
                                   tooltip="Вернуть прошлую версию или поставить другую")
        self.ver_row = Row("tg-ws-proxy", "", self.btn_rollback,
                           button("Проверить", "ghost", icon="refresh", on_click=lambda: hub.check_updates()),
                           self.btn_update)
        ver.add(self.ver_row)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        ver.lay.addWidget(self.progress)
        self.add_section("Версия", ver)

        # --- прокси ---
        main = Group()
        self.toggle = ToggleSwitch()
        self.toggle.clicked.connect(lambda checked: hub.set_tg_enabled(checked))
        self.status_row = Row("Использовать Telegram-прокси", "", self.toggle)
        main.add(self.status_row)
        self.link_row = Row("Подключение", "",
                            button("Скопировать", "ghost", icon="copy", on_click=self._copy),
                            button("Подключить", "primary", on_click=self._connect))
        main.add(self.link_row)
        self.add_section("Прокси", main)

        # --- параметры ---
        cfg = Group()
        self.host = QLineEdit()
        self.host.setFixedWidth(150)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setFixedWidth(84)
        self.secret = QLineEdit()
        self.secret.setReadOnly(True)
        self.secret.setProperty("mono", True)
        self.secret.setFixedWidth(290)
        self.dc = QLineEdit()
        self.dc.setPlaceholderText("2:149.154.167.220, 4:149.154.167.220")
        self.dc.setFixedWidth(290)
        self.fake_tls = QLineEdit()
        self.fake_tls.setPlaceholderText("не используется")
        self.fake_tls.setFixedWidth(220)
        self.buf = QSpinBox()
        self.buf.setRange(4, 4096)
        self.buf.setSuffix(" КБ")
        self.buf.setFixedWidth(100)
        self.pool = QSpinBox()
        self.pool.setRange(0, 32)
        self.pool.setFixedWidth(64)
        self.cf = ToggleSwitch()
        cfg.add(Row("Адрес и порт", "127.0.0.1 — доступно только этому компьютеру", self.host, self.port))
        cfg.add(Row("Ключ", "После смены Telegram нужно подключить заново", self.secret,
                    button("Новый", "ghost", on_click=self._new_secret)))
        cfg.add(Row("Дата-центры", "Куда направлять DC Telegram: «номер:IP» через запятую", self.dc))
        cfg.add(Row("Резерв через Cloudflare", "Если прямое подключение блокируется", self.cf))
        cfg.add(Row("Fake TLS", "Маскировка под обычный сайт — необязательно", self.fake_tls))
        cfg.add(Row("Буфер и пул", "Размер буфера и число заготовленных соединений", self.buf, self.pool))
        self.btn_save = button("Сохранить", "primary", on_click=self._save)
        cfg.add(Row("", "", button("Отменить", "ghost", on_click=self.load), self.btn_save, min_height=48))
        self.add_section("Параметры", cfg)
        self.body.addStretch(1)

        hub.tgChanged.connect(self.refresh)
        hub.updatesChanged.connect(self.refresh)
        self.load()
        self.refresh()

    def load(self) -> None:
        s = self.hub.settings
        self.host.setText(s.get("tg_host"))
        self.port.setValue(int(s.get("tg_port")))
        self.secret.setText(s.get("tg_secret"))
        self.dc.setText(", ".join(s.get("tg_dc_ip") or []))
        self.fake_tls.setText(s.get("tg_fake_tls_domain"))
        self.buf.setValue(int(s.get("tg_buf_kb")))
        self.pool.setValue(int(s.get("tg_pool_size")))
        self.cf.set_silent(bool(s.get("tg_cfproxy")))
        set_prop(self.dc, "invalid", False)

    def _save(self) -> None:
        dc = [d.strip() for d in self.dc.text().split(",") if d.strip()]
        bad = [d for d in dc if not DC_RE.match(d)]
        set_prop(self.dc, "invalid", bool(bad))
        if bad:
            self.hub.toast.emit(f"Неверный формат: {bad[0]} — нужно «номер:IP»", "error")
            return
        self.hub.settings.update({
            "tg_host": self.host.text().strip() or "127.0.0.1",
            "tg_port": self.port.value(),
            "tg_secret": self.secret.text().strip(),
            "tg_dc_ip": dc,
            "tg_fake_tls_domain": self.fake_tls.text().strip(),
            "tg_buf_kb": self.buf.value(),
            "tg_pool_size": self.pool.value(),
            "tg_cfproxy": self.cf.isChecked(),
        })
        self.hub.toast.emit("Параметры сохранены", "ok")
        self.hub.restart_tg()
        self.refresh()

    def _new_secret(self) -> None:
        if confirm(self, "Сменить ключ?", "После смены прокси в Telegram придётся подключить заново.", "Сменить"):
            self.secret.setText(os.urandom(16).hex())

    def _connect(self) -> None:
        QDesktopServices.openUrl(QUrl(self.hub.tg.link()))

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.hub.tg.link())
        self.hub.toast.emit("Ссылка для Telegram скопирована", "ok")

    def refresh(self) -> None:
        hub = self.hub
        installed = hub.tg.is_installed()
        self.toggle.set_silent(hub.tg_enabled)
        self.toggle.setEnabled(installed)
        self.status_row.set_sub(tg_status_html(hub) + "<br>Запускается и выключается вместе с главной кнопкой обхода")
        self.link_row.set_sub("Откроет Telegram и предложит добавить этот прокси. Нужно сделать один раз.")
        if not installed:
            self.notice.show_message(
                "Не найдены файлы Telegram-прокси — похоже, их удалил антивирус. Добавьте папку FLEETHUB "
                "в исключения антивируса и нажмите «Восстановить».",
                button("Восстановить", "primary", on_click=hub.restore_components))
        else:
            self.notice.hide()
        cur, latest = hub.tg.version(), hub.latest.get("tg")
        if latest and hub.update_available("tg"):
            vsub = f"Установлена {cur or '—'}  ·  доступна <b>{latest}</b>"
        elif latest and latest == hub.skipped_version("tg"):
            vsub = f"Установлена {cur or '—'}  ·  {latest} пропущена"
        elif latest:
            vsub = f"Установлена {cur}  ·  актуальная версия"
        else:
            vsub = f"Установлена {cur or '—'}"
        self.ver_row.set_sub(vsub)
        self.btn_update.setVisible(hub.update_available("tg"))
        self.btn_update.setText(f"Обновить до {latest}" if latest else "Обновить")
        downloading = "tg" in hub.download
        self.btn_rollback.setVisible(installed)
        self.btn_rollback.setEnabled(not downloading and not hub.tg_busy)
        self.progress.setVisible(downloading)
        if downloading:
            v = hub.download["tg"]
            self.progress.setRange(0, 0 if v < 0 else 100)
            self.progress.setValue(int(max(v, 0) * 100))
