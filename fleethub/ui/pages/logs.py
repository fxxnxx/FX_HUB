"""Логи: FLEETHUB, вывод winws (zapret) и TG WS Proxy. Обновляются на лету."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QFrame, QPlainTextEdit, QVBoxLayout

from fleethub import paths, system
from fleethub.ui import theme
from fleethub.ui.widgets import Page, Segmented, button, hbox

SOURCES = {
    "zapret": ("Обход", paths.ZAPRET_LOG),
    "tg": ("Telegram", paths.TGPROXY_LOG),
    "app": ("FLEETHUB", paths.APP_LOG),
}
MAX_BYTES = 200_000


class LogsPage(Page):
    def __init__(self, hub):
        super().__init__("Логи", "Если что-то не работает — причина обычно видна здесь.")
        self.hub = hub
        self.current = "zapret"
        self._size = -1
        self.tabs = Segmented([(k, v[0]) for k, v in SOURCES.items()])
        self.tabs.changed.connect(self._switch)
        self.tabs.set_value(self.current)
        self.body.addLayout(hbox(self.tabs, None,
                                 button("Открыть папку", "ghost", icon="folder", on_click=lambda: system.open_path(paths.LOGS))))
        box = QFrame()
        box.setObjectName("Group")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(1, 1, 1, 1)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setFont(theme.mono_font(12))
        self.view.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.view.setMinimumHeight(480)
        self.view.setStyleSheet(f"QPlainTextEdit {{ border: none; background: transparent; padding: 12px 14px; "
                                f"color: {theme.TEXT_2}; }}")
        bl.addWidget(self.view)
        self.body.addWidget(box, 1)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._reload)

    def _switch(self, key: str) -> None:
        self.current = key
        self._size = -1
        self._reload()

    def _reload(self) -> None:
        f = SOURCES[self.current][1]
        try:
            size = f.stat().st_size
        except OSError:
            self.view.setPlainText("Пока пусто.")
            self._size = -1
            return
        if size == self._size:
            return
        self._size = size
        with open(f, "rb") as fh:
            if size > MAX_BYTES:
                fh.seek(size - MAX_BYTES)
            text = fh.read().decode("utf-8", errors="replace")
        bar = self.view.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        self.view.setPlainText(text)
        if at_bottom:
            bar.setValue(bar.maximum())

    def on_show(self) -> None:
        self._size = -1
        self._reload()
        self.timer.start()

    def on_hide(self) -> None:
        self.timer.stop()
