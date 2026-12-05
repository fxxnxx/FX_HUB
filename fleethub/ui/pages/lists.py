"""Свои списки: какие сайты обходить, какие не трогать, и цели для проверки."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QFrame, QPlainTextEdit, QVBoxLayout

from fleethub import paths
from fleethub.ui import theme
from fleethub.ui.widgets import Page, Segmented, button, hbox, label

LISTS = {
    "general": ("Свои сайты", "list-general-user.txt",
                "Домены, которые нужно пропускать через обход, по одному в строке. Поддомены включаются "
                "сами: youtube.com покрывает и www.youtube.com."),
    "exclude": ("Исключения", "list-exclude-user.txt",
                "Домены, которые обход трогать не должен — например, банки или Госуслуги, если начали глючить."),
    "ipexclude": ("Исключённые IP", "ipset-exclude-user.txt",
                  "IP-адреса и подсети, которые не трогать. Например: 192.168.0.0/16"),
    "targets": ("Цели проверки", None,
                "Сайты для «Проверить доступ» и автоподбора. Формат Flowseal: Имя = \"https://адрес\". "
                "Строка «### Название» задаёт группу."),
}


class ListsPage(Page):
    def __init__(self, hub):
        super().__init__("Списки", "Свои сайты для обхода и исключения. Строки, начинающиеся с #, — комментарии.")
        self.hub = hub
        self.current = "general"
        self.tabs = Segmented([(k, v[0]) for k, v in LISTS.items()])
        self.tabs.changed.connect(self._switch)
        self.body.addLayout(hbox(self.tabs, None))
        self.hint = label("", "sub", wrap=True)
        self.body.addWidget(self.hint)

        box = QFrame()
        box.setObjectName("Group")
        bl = QVBoxLayout(box)
        bl.setContentsMargins(1, 1, 1, 1)
        self.editor = QPlainTextEdit()
        self.editor.setFont(theme.mono_font(13))
        self.editor.setMinimumHeight(360)
        self.editor.setStyleSheet("QPlainTextEdit { border: none; background: transparent; padding: 14px 16px; }")
        self.editor.setPlaceholderText("example.com")
        self.editor.textChanged.connect(lambda: self.status.setText("Есть несохранённые изменения"))
        bl.addWidget(self.editor)
        self.body.addWidget(box, 1)

        self.status = label("", "faint")
        self.btn_restart = button("Сохранить и перезапустить обход", "ghost", on_click=lambda: self._save(restart=True))
        self.body.addLayout(hbox(self.status, None, self.btn_restart, button("Сохранить", "primary", on_click=self._save)))
        self.tabs.set_value("general")
        self._load()

    def _file(self, key: str) -> Path:
        name = LISTS[key][1]
        return paths.LISTS / name if name else self.hub.zapret.dir / "utils" / "targets.txt"

    def _switch(self, key: str) -> None:
        self.current = key
        self._load()

    def _load(self) -> None:
        key = self.current
        self.hint.setText(LISTS[key][2])
        f = self._file(key)
        try:
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            text = ""
        self.editor.blockSignals(True)
        self.editor.setPlainText(text)
        self.editor.blockSignals(False)
        self.status.setText(f.name)
        self.btn_restart.setVisible(key != "targets" and self.hub.zapret_running)

    def _save(self, restart: bool = False) -> None:
        if self.current == "targets" and not self.hub.zapret.is_installed():
            self.hub.toast.emit("Сначала установите стратегии Flowseal", "error")
            return
        f = self._file(self.current)
        f.parent.mkdir(parents=True, exist_ok=True)
        text = self.editor.toPlainText()
        f.write_text(text if not text or text.endswith("\n") else text + "\n", encoding="utf-8")
        self.status.setText("Сохранено")
        if restart and self.hub.zapret_running:
            self.hub.start_zapret()
        else:
            self.hub.toast.emit("Сохранено" + (" — применится при следующем включении" if self.hub.zapret_running else ""), "ok")

    def on_show(self) -> None:
        self._load()
