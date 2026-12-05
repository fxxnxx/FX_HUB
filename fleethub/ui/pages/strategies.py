"""Стратегии Flowseal: версия и обновление, настройки обхода, автоподбор, список."""
from __future__ import annotations

import re
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLineEdit, QProgressBar, QPushButton

from fleethub.services.zapret import strategy_label
from fleethub.ui import icons, theme
from fleethub.ui.versions import choose_version
from fleethub.ui.widgets import Group, Page, Row, ScoreBar, Segmented, button, label, repolish, set_prop

PORTS_RE = re.compile(r"^\s*\d+(-\d+)?(\s*,\s*\d+(-\d+)?)*\s*$")


class StrategyRow(Row):
    def __init__(self, page: "StrategiesPage", name: str):
        star = QPushButton()
        star.setProperty("kind", "icon")
        star.setCursor(Qt.PointingHandCursor)
        star.setToolTip("В избранное — будет первой в списке на главной")
        ping = label("", "metric")
        ping.setMinimumWidth(62)
        ping.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bar = ScoreBar()
        score = label("", "metric")
        score.setMinimumWidth(44)
        score.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        use = button("Выбрать", "ghost", on_click=lambda: page.hub.select_strategy(name))
        use.setMinimumWidth(96)
        super().__init__(strategy_label(name), "", ping, 10, bar, score, use, hover=True, min_height=44)
        self.star, self.ping, self.bar, self.score, self.use = star, ping, bar, score, use
        self.layout().insertWidget(0, star)
        self.layout().setContentsMargins(8, 4, 10, 4)
        self.page, self.name = page, name
        star.clicked.connect(self._toggle_fav)

    def update_row(self, favs: set, results: dict, active: str, running: bool, disabled: bool,
                   best: str | None = None) -> None:
        fav = self.name in favs
        self.star.setIcon(icons.icon("star", theme.WARN if fav else theme.TEXT_3, 14, fill=fav))
        r = results.get(self.name)
        self.ping.setText("")
        if r and r.get("error"):
            self.bar.set_ratio(0.0)
            self.score.setText("ошибка")
            self.score.setStyleSheet(f"color: {theme.ERR};")
            self.setToolTip(r["error"])
        elif r and r.get("total"):
            self.bar.set_ratio(r["ok"] / r["total"])
            self.score.setText(f"{r['ok']}/{r['total']}")
            self.score.setStyleSheet(f"color: {theme.TEXT_2};")
            ms = r.get("ms")
            if ms:
                # самая быстрая из рабочих — цветом акцента
                color = theme.accent if self.name == best else theme.TEXT_2 if r["ok"] == r["total"] else theme.TEXT_3
                self.ping.setText(f"{ms} мс")
                self.ping.setStyleSheet(f"color: {color};")
            groups = r.get("groups") or {}
            when = time.strftime("%d.%m %H:%M", time.localtime(r.get("ts", 0)))
            lines = [f"Проверено {when}"]
            if ms:
                lines.append(f"Пинг (среднее время ответа сайтов): {ms} мс"
                             + ("  — самая быстрая из рабочих" if self.name == best else ""))
            lines += [f"{g}: {ok}/{t}" for g, (ok, t) in groups.items()]
            self.setToolTip("\n".join(lines))
        else:
            self.bar.set_ratio(None)
            self.score.setText("—")
            self.score.setStyleSheet(f"color: {theme.TEXT_3};")
            self.setToolTip("")
        is_active = self.name == active
        set_prop(self, "active", is_active)
        if is_active:
            self.use.setText("Работает" if running else "Выбрана")
            self.use.setIcon(icons.icon("check", theme.accent if running else theme.TEXT_2, 14))
        else:
            self.use.setText("Выбрать")
            self.use.setIcon(QIcon())
        self.use.setEnabled(not is_active and not disabled)
        self.title_lbl.setStyleSheet(f"font-weight: {600 if is_active else 400};")

    def _toggle_fav(self):
        s = self.page.hub.settings
        favs = list(s.get("zapret_favorites") or [])
        favs.remove(self.name) if self.name in favs else favs.append(self.name)
        s.set("zapret_favorites", favs)
        self.page.hub.zapretChanged.emit()


class StrategiesPage(Page):
    def __init__(self, hub):
        super().__init__("Стратегии", "Готовые наборы настроек обхода от Flowseal. Если что-то перестало "
                                      "открываться — обновитесь или подберите другую стратегию.")
        self.hub = hub
        self.rows: dict[str, StrategyRow] = {}
        self._pending = False

        # --- версия ---
        ver = Group()
        self.btn_rollback = button("Откатить", "ghost", icon="rollback",
                                   on_click=lambda: choose_version(self, hub, "zapret"),
                                   tooltip="Вернуть прошлую версию или поставить другую")
        self.btn_check = button("Проверить", "ghost", icon="refresh", on_click=lambda: hub.check_updates())
        self.btn_update = button("Обновить", "primary", on_click=hub.update_zapret)
        self.ver_row = Row("zapret-discord-youtube", "", self.btn_rollback, self.btn_check, self.btn_update)
        ver.add(self.ver_row)
        self.ver_progress = QProgressBar()
        self.ver_progress.setTextVisible(False)
        self.ver_progress.hide()
        ver.lay.addWidget(self.ver_progress)
        self.add_section("Версия", ver)

        # --- настройки ---
        opts = Group()
        self.game = Segmented([("off", "Выкл"), ("all", "TCP и UDP"), ("tcp", "TCP"), ("udp", "UDP")])
        self.game.changed.connect(self._set_game)
        opts.add(Row("Game Filter", "Игры и приложения на портах выше 1024. Включайте, если не работают "
                                    "игры или голос в них.", self.game))
        self.tcp_ports = QLineEdit()
        self.udp_ports = QLineEdit()
        for w, key in ((self.tcp_ports, "zapret_game_tcp_range"), (self.udp_ports, "zapret_game_udp_range")):
            w.setPlaceholderText("1024-65535")
            w.setFixedWidth(150)
            w.setText(hub.settings.get(key))
            w.editingFinished.connect(lambda w=w, key=key: self._save_ports(w, key))
        self.ports_row = Row("Порты Game Filter", "Можно исключить диапазон, например 1024-1934,1936-65535",
                             label("TCP", "faint"), self.tcp_ports, label("UDP", "faint"), self.udp_ports)
        opts.add(self.ports_row)
        self.ipset = Segmented([("none", "Выкл"), ("loaded", "Список Flowseal"), ("any", "Все IP")])
        self.ipset.changed.connect(self._set_ipset)
        opts.add(Row("IPSet", "Обход по IP-адресам: Cloudflare, игровые серверы. «Все IP» даёт максимальный "
                              "охват, но может ломать отдельные сайты.", self.ipset))
        opts.add(Row("Список IP Flowseal", "Свежий список подсетей с GitHub",
                     button("Обновить", "ghost", icon="download", on_click=hub.update_ipset)))
        self.btn_restart = button("Перезапустить обход", on_click=self._restart)
        self.restart_row = Row("Изменения применятся при следующем включении", "", self.btn_restart)
        opts.add(self.restart_row)
        self.add_section("Настройки обхода", opts)

        # --- автоподбор ---
        auto = Group()
        self.btn_test = button("Проверить все", "primary", on_click=self._toggle_test)
        self.test_row = Row("Подбор стратегии", "", self.btn_test)
        auto.add(self.test_row)
        self.test_progress = QProgressBar()
        self.test_progress.setTextVisible(False)
        self.test_progress.hide()
        auto.lay.addWidget(self.test_progress)
        self.btn_best = button("Включить", "accent", on_click=self._apply_best)
        self.best_row = Row("", "", self.btn_best)
        auto.add(self.best_row)
        self.add_section("Автоподбор", auto)

        # --- список ---
        self.count = label("", "faint")
        self.list_group = Group()
        self.add_section("Все стратегии", self.list_group, self.count)
        self.body.addStretch(1)

        hub.zapretChanged.connect(self.refresh)
        hub.updatesChanged.connect(self.refresh_version)
        hub.testProgress.connect(self._on_test)
        self.refresh()
        self.refresh_version()

    def on_show(self) -> None:
        self.refresh()
        self.refresh_version()

    # ---------- версия ----------

    def refresh_version(self) -> None:
        hub = self.hub
        cur = hub.zapret.version()
        latest = hub.latest.get("zapret")
        if not cur:
            sub = "Файлы не найдены — восстановите их на главной"
        elif latest and hub.update_available("zapret"):
            sub = f"Установлена {cur}  ·  доступна <b>{latest}</b>"
        elif latest and latest == hub.skipped_version("zapret"):
            sub = f"Установлена {cur}  ·  {latest} пропущена"
        elif latest:
            sub = f"Установлена {cur}  ·  актуальная версия"
        else:
            sub = f"Установлена {cur}"
        self.ver_row.set_sub(sub)
        downloading = "zapret" in hub.download
        self.ver_progress.setVisible(downloading)
        if downloading:
            v = hub.download["zapret"]
            self.ver_progress.setRange(0, 0 if v < 0 else 100)
            self.ver_progress.setValue(int(max(v, 0) * 100))
        self.btn_update.setVisible(bool(cur) and hub.update_available("zapret"))
        self.btn_update.setText(f"Обновить до {latest}")
        self.btn_update.setEnabled(not downloading)
        self.btn_rollback.setVisible(bool(cur))
        self.btn_rollback.setEnabled(not downloading)
        self.ports_row.setVisible(self._supports_ports())

    def _supports_ports(self) -> bool:
        try:
            return "GameFilterTCPRange" in (self.hub.zapret.dir / "service.bat").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return False

    # ---------- настройки ----------

    def _set_game(self, mode: str) -> None:
        self.hub.settings.set("zapret_game_filter", mode)
        self._changed()

    def _save_ports(self, w: QLineEdit, key: str) -> None:
        text = w.text().strip()
        ok = not text or bool(PORTS_RE.match(text))
        set_prop(w, "invalid", not ok)
        if ok and text.replace(" ", "") != self.hub.settings.get(key):
            self.hub.settings.set(key, text.replace(" ", ""))
            self._changed()

    def _set_ipset(self, mode: str) -> None:
        self.hub.settings.set("zapret_ipset_mode", mode)
        self._changed()

    def _changed(self) -> None:
        self._pending = True
        self.refresh()

    def _restart(self) -> None:
        self._pending = False
        self.hub.restart_zapret_if_running()

    # ---------- подбор ----------

    def _toggle_test(self) -> None:
        if self.hub.test_running:
            self.hub.cancel_test()
            self.btn_test.setEnabled(False)
            self.test_row.set_sub("Останавливаю после текущей стратегии…")
        else:
            self.hub.run_strategy_test(self.hub.zapret.strategies())

    def _on_test(self, info: dict) -> None:
        if info.get("stage") == "done":
            self.test_progress.hide()
            self.btn_test.setEnabled(True)
        else:
            self.test_progress.show()
            self.test_progress.setRange(0, info["total"])
            self.test_progress.setValue(info["index"])
            if info.get("stage") == "run":
                self.test_row.set_sub(f"Проверяю {strategy_label(info['name'])} — "
                                      f"{info['index'] + 1} из {info['total']}")
        self.refresh()

    def _apply_best(self) -> None:
        best = self.hub.best_strategy()
        if best:
            self.hub.select_strategy(best)
            if not self.hub.zapret_running:
                self.hub.start_zapret(best)

    # ---------- общее обновление ----------

    def refresh(self) -> None:
        hub = self.hub
        s = hub.settings
        self.game.set_value(s.get("zapret_game_filter"))
        self.ipset.set_value(s.get("zapret_ipset_mode"))
        self.restart_row.setVisible(hub.zapret_running and self._pending)
        if not hub.zapret_running:
            self._pending = False

        testing = hub.test_running
        self.btn_test.setText("Остановить" if testing else "Проверить все")
        self.btn_test.setProperty("kind", "danger" if testing else "primary")
        repolish(self.btn_test)
        self.btn_test.setEnabled(hub.zapret.is_installed() and (testing or not hub.zapret_busy))
        results = s.get("zapret_test_results") or {}
        best = hub.best_strategy()
        if not testing:
            self.test_row.set_sub(f"По очереди включит все {len(hub.zapret.strategies())} стратегий, проверит сайты "
                                  "из «Целей проверки» и оставит включённой лучшую. Займёт 2–5 минут.")
        if best and not testing:
            r = results[best]
            when = time.strftime("%d.%m в %H:%M", time.localtime(r.get("ts", 0)))
            self.best_row.set_title(f"Лучшая — {strategy_label(best)}")
            ping = f"  ·  пинг {r['ms']} мс" if r.get("ms") else ""
            self.best_row.set_sub(f"{r['ok']} из {r['total']} проверок{ping}  ·  проверено {when}")
            self.btn_best.setVisible(best != hub.strategy or not hub.zapret_running)
            self.btn_best.setText("Включить" if best != hub.strategy else "Включить обход")
            self.best_row.show()
        else:
            self.best_row.hide()

        names = hub.zapret.strategies()
        self.count.setText(str(len(names)) if names else "")
        if list(self.rows) != names:
            self.list_group.clear()
            self.rows = {}
            for n in names:
                self.rows[n] = self.list_group.add(StrategyRow(self, n))
        favs = set(s.get("zapret_favorites") or [])
        for row in self.rows.values():
            row.update_row(favs, results, hub.strategy, hub.zapret_running, hub.zapret_busy or testing, best)
