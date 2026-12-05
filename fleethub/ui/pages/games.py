"""Игры: WarLink — игровой туннель Max Alekseyev (установка, запуск, версия, ссылки на автора)."""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QProgressBar

from fleethub import system
from fleethub.services import warlink
from fleethub.ui import theme
from fleethub.ui.widgets import Group, Notice, Page, Row, button


def _open(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))


def _dot(color: str, text: str) -> str:
    return f'<span style="color:{color}">●</span>&nbsp; {text}'


def warlink_status_html(hub) -> str:
    """Короткий статус WarLink: для этой страницы и для «Главной»."""
    if "warlink" in hub.download:
        v = hub.download["warlink"]
        return _dot(theme.WARN, "Скачиваю с GitHub автора…" + (f" {int(v * 100)}%" if v >= 0 else ""))
    if not hub.warlink.is_installed():
        return f"Не установлен · игровой туннель для {warlink.GAMES}"
    if hub.warlink_running and hub.warlink_tunnel:
        return _dot(theme.accent, "Открыт · игровой туннель подключён")
    if hub.warlink_running:
        return _dot(theme.OK, "Открыт")
    return "Закрыт"


class GamesPage(Page):
    def __init__(self, hub):
        super().__init__("Игры", f"WarLink от Max Alekseyev — бесплатный игровой туннель для {warlink.GAMES}. "
                                 "Когда обычного обхода мало, WarLink пускает трафик игры через сервер автора, "
                                 "а браузер и остальные программы работают напрямую.", badge="бета")
        self.hub = hub
        self.notice = Notice("warn")
        self.body.addWidget(self.notice)

        # --- WarLink ---
        main = Group()
        self.btn_main = button("Открыть WarLink", "primary", on_click=hub.launch_warlink)
        self.status_row = Row("WarLink", "", self.btn_main, icon="gamepad")
        main.add(self.status_row)
        self.pause_row = Row("Обход FLEETHUB во время игры", "")
        main.add(self.pause_row)
        self.add_section("WarLink", main)

        # --- версия ---
        ver = Group()
        self.btn_update = button("Обновить", "primary", on_click=hub.update_warlink)
        self.btn_check = button("Проверить", "ghost", icon="refresh", on_click=lambda: hub.check_updates())
        self.ver_row = Row("WarLink.exe", "", self.btn_check, self.btn_update)
        ver.add(self.ver_row)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.hide()
        ver.lay.addWidget(self.progress)
        ver.add(Row("Папка", f'<span style="font-family: Cascadia Mono, Consolas; font-size: 12px">'
                             f'{hub.warlink.dir}</span>',
                    button("Открыть", "ghost", icon="folder", on_click=self._open_folder)))
        self.add_section("Версия", ver)

        # --- автор ---
        about = Group()
        about.add(Row("Max Alekseyev", "Автор WarLink. Открытый проект под лицензией MIT. FLEETHUB только скачивает "
                                       "его с GitHub автора и запускает",
                      button("GitHub", "ghost", icon="external", on_click=lambda: _open(warlink.REPO_URL))))
        about.add(Row("Поддержать автора", "Игровые серверы WarLink автор оплачивает сам, "
                                           "а пользоваться ими можно бесплатно",
                      button("Boosty", "ghost", icon="external", on_click=lambda: _open(warlink.DONATE_URL))))
        about.add(Row("Вопросы и ошибки WarLink", "Пишите автору в обсуждениях на GitHub",
                      button("Обсуждения", "ghost", icon="external",
                             on_click=lambda: _open(warlink.DISCUSSIONS_URL))))
        about.add(Row("Важно знать", "Мест на серверах WarLink ограниченное число. При подключении WarLink "
                                     "включает в Windows сетевые настройки для игр (QoS) и раз в минуту "
                                     "отправляет автору статистику пинга, без личных данных"))
        self.add_section("Автор", about)
        self.body.addStretch(1)

        hub.warlinkChanged.connect(self.refresh)
        hub.updatesChanged.connect(self.refresh)
        hub.zapretChanged.connect(self.refresh)
        self.refresh()

    def _open_folder(self) -> None:
        folder = self.hub.warlink.dir
        folder.mkdir(parents=True, exist_ok=True)
        system.open_path(folder)

    def refresh(self) -> None:
        hub = self.hub
        wl = hub.warlink
        installed = wl.is_installed()
        downloading = "warlink" in hub.download

        if wl.path_warning():
            self.notice.show_message("В пути к папке FLEETHUB есть русские буквы или спецсимволы — WarLink будет "
                                     "предупреждать об этом при каждом запуске. Лучше перенести FLEETHUB, "
                                     "например, в C:\\FLEETHUB.")
        else:
            self.notice.hide()

        self.status_row.set_sub(warlink_status_html(hub))
        self.btn_main.setEnabled(not downloading)
        self.btn_main.setText("Показать WarLink" if hub.warlink_running else
                              "Открыть WarLink" if installed else "Установить")

        pause = ("Пока открыт WarLink, обход FLEETHUB на паузе: при подключении WarLink сам закрывает другие "
                 "обходы. Когда закроете WarLink, обход включится обратно. YouTube и Discord во время игры — "
                 "через «Комплексный режим» в самом WarLink.")
        if hub.zapret_paused:
            pause = _dot(theme.WARN, "Сейчас на паузе — включится, когда закроете WarLink") + "<br>" + pause
        self.pause_row.set_sub(pause)

        cur, latest = wl.version(), hub.latest.get("warlink")
        if not installed:
            vsub = "Не установлен. Скачается из релизов автора на GitHub, около 36 МБ"
        elif latest and hub.update_available("warlink"):
            vsub = f"Установлена {cur or '—'}  ·  доступна <b>{latest}</b>"
        elif latest:
            vsub = f"Установлена {cur}  ·  актуальная версия"
        else:
            vsub = f"Установлена {cur or '—'}"
        if installed:
            vsub += "<br>WarLink и сам обновляется при каждом запуске"
        self.ver_row.set_sub(vsub)
        self.btn_check.setVisible(installed)
        self.btn_update.setVisible(installed and hub.update_available("warlink") and not downloading)
        if latest:
            self.btn_update.setText(f"Обновить до {latest}")
        self.progress.setVisible(downloading)
        if downloading:
            v = hub.download["warlink"]
            self.progress.setRange(0, 0 if v < 0 else 100)
            self.progress.setValue(int(max(v, 0) * 100))
