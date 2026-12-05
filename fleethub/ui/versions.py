"""Окно «Откатить»: выбрать другую версию стратегий Flowseal или TG WS Proxy.

Сохранённые копии (data/backups) ставятся мгновенно и без интернета. Остальные версии
подгружаются из списка релизов на GitHub и скачиваются оттуда же.
"""
from __future__ import annotations

from fleethub import net
from fleethub.ui.widgets import Dialog, NoWheelCombo, label

NAMES = {"zapret": "стратегии Flowseal", "tg": "TG WS Proxy"}


class VersionsDialog(Dialog):
    def __init__(self, parent, hub, key: str):
        self.hub, self.key = hub, key
        svc = hub.zapret if key == "zapret" else hub.tg
        self.current = svc.version()
        super().__init__(parent, f"Откатить {NAMES[key]}",
                         f"Сейчас установлена {self.current or '—'}. Она уйдёт в резервную копию, "
                         f"так что к ней можно будет вернуться здесь же.")
        self.combo = NoWheelCombo()
        self.content.addWidget(self.combo)
        self.status = label("Загружаю список версий с GitHub…", "faint", wrap=True)
        self.content.addWidget(self.status)

        self.saved = hub.saved_versions(key)
        for ver, folder in self.saved:
            self.combo.addItem(f"{ver}  ·  сохранённая копия", (ver, "", folder))

        self.add_button("Отмена", "ghost", self.reject)
        self.btn_ok = self.add_button("Установить", "primary", self.accept)
        self.btn_ok.setDefault(True)
        self._sync()
        hub.fetch_release_tags(key, self._on_tags, self._on_fail)

    def _sync(self) -> None:
        self.btn_ok.setEnabled(self.combo.count() > 0)

    def _on_tags(self, tags: list[str]) -> None:
        try:
            have = {v for v, _ in self.saved} | {self.current}
            newest = tags[0].lstrip("v") if tags else ""
            for tag in tags:
                ver = tag.lstrip("v")
                if ver in have:
                    continue
                note = "новее установленной" if self.current and net.version_key(ver) > net.version_key(self.current) else "скачать с GitHub"
                if ver == newest and ver == self.hub.skipped_version(self.key):
                    note = "пропущена"
                self.combo.addItem(f"{ver}  ·  {note}", (ver, tag, None))
            self.status.setText("Сохранённые копии ставятся сразу, остальные скачиваются с GitHub автора.")
            self._sync()
        except RuntimeError:   # окно уже закрыли
            pass

    def _on_fail(self, e: Exception) -> None:
        try:
            self.status.setText("GitHub недоступен — можно выбрать только сохранённые копии."
                                if self.saved else "GitHub недоступен, а сохранённых копий нет.")
        except RuntimeError:
            pass

    def choice(self):
        return self.combo.currentData()


def choose_version(parent, hub, key: str) -> None:
    dlg = VersionsDialog(parent, hub, key)
    if dlg.exec() and dlg.choice():
        ver, tag, folder = dlg.choice()
        hub.install_component_version(key, ver, tag=tag, backup=folder)
