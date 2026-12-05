"""Центр управления: связывает сервисы и интерфейс.

Всё долгое (запуск winws, DNS, загрузки) выполняется в фоновых потоках,
а результат возвращается в интерфейс через сигнал Qt — окно не подвисает.
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from fleethub import APP_VERSION, net, paths, system
from fleethub.log import log
from fleethub.services import bundled, selfupdate, tester
from fleethub.services.dns import DnsService
from fleethub.services import geohosts
from fleethub.services.geohosts import GeoHostsService
from fleethub.services.tgproxy import TgProxyIncompatible, TgProxyService, read_version as tg_version
from fleethub.services.warlink import WarLinkService
from fleethub.services.zapret import ConflictError, ZapretService, strategy_label, read_version as zapret_version


class Hub(QObject):
    zapretChanged = Signal()
    tgChanged = Signal()
    dnsChanged = Signal()
    warlinkChanged = Signal()
    updatesChanged = Signal()
    conflictsChanged = Signal()
    testProgress = Signal(object)
    toast = Signal(str, str)                 # текст, вид: info | ok | warn | error
    notify = Signal(str, str)                # фоновое событие: в окне — плашка, в трее — уведомление
    quitRequested = Signal()                 # закрыть программу (для установки обновления)
    conflict = Signal(list, object)          # что мешает, функция «остановить и повторить»
    _invoke = Signal(object, object)

    GOOD_RATIO = 0.9                         # стратегия «работает», если прошло ≥ 90% проверок

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.zapret = ZapretService(settings)
        self.tg = TgProxyService(settings)
        self.dns = DnsService(settings)
        self.warlink = WarLinkService(settings)
        self.geohosts = GeoHostsService(settings)

        self.zapret_running = False
        self.zapret_busy = False
        self.zapret_error = ""
        self.zapret_since: float | None = None   # когда включился обход (для «работает N мин»)
        self.tg_running = False
        self.tg_busy = False
        self.tg_error = ""
        self.dns_adapters: list = []
        self.dns_active = "auto"
        self.dns_busy = False
        self.dns_ping: dict[str, float | None] = {}
        self.dns_plain: set[str] = set()         # серверы, до которых DoH не проходит, а обычный запрос — да
        self.dns_ai: dict[str, tuple[str, bool]] = {}   # профиль → (открывает ли нейросети, проверяли без DoH)
        self.geohosts_busy = False
        self.latest: dict[str, str] = {}
        self.download: dict[str, Any] = {}   # компонент → прогресс 0..1
        self.conflicts: list[str] = []
        self.test_running = False
        self.autopick_stage = ""             # "" | "check" (проверяю текущую) | "pick" (подбираю)
        self._test_cancel = threading.Event()
        self._dns_fail = 0
        self._dns_dead = ""                  # о каком профиле уже сообщили, что он не отвечает
        self.warlink_running = False         # открыт WarLink (наш или любой другой копии)
        self.warlink_tunnel = False          # в WarLink подключён игровой туннель
        self._warlink_gone = 0               # сколько проверок подряд WarLink не видно

        self._invoke.connect(self._on_invoke)
        self._poll = QTimer(self)
        self._poll.setInterval(3000)
        self._poll.timeout.connect(self.refresh_states)
        self._dns_watch = QTimer(self)
        self._dns_watch.setInterval(5 * 60 * 1000)
        self._dns_watch.timeout.connect(self.dns_watch_tick)
        self._xbox_timer = QTimer(self)
        self._xbox_timer.setInterval(6 * 60 * 60 * 1000)
        self._xbox_timer.timeout.connect(lambda: self.xbox_autoupdate())
        self._xbox_timer.timeout.connect(lambda: self.geohosts_update())   # тот же шаг — 6 часов
        self.app_update: dict | None = None       # новая версия программы (из latest.json)
        self._app_timer = QTimer(self)
        self._app_timer.setInterval(6 * 60 * 60 * 1000)
        self._app_timer.timeout.connect(lambda: self.check_app_update(silent=True))
        self._app_timer.timeout.connect(lambda: self.check_updates(silent=True))   # стратегии и прокси

    # ---------- фоновые задачи ----------

    def run_bg(self, fn: Callable[[], Any], done: Callable[[Any], None] | None = None,
               error: Callable[[Exception], None] | None = None) -> None:
        def worker():
            try:
                result = fn()
            except Exception as e:  # noqa: BLE001 — любую ошибку показываем пользователю
                log.exception("Ошибка фоновой задачи")
                self._invoke.emit(error or self._show_error, e)
            else:
                if done:
                    self._invoke.emit(done, result)
        threading.Thread(target=worker, daemon=True).start()

    def call_in_ui(self, fn: Callable[[Any], None], arg: Any = None) -> None:
        self._invoke.emit(fn, arg)

    @Slot(object, object)
    def _on_invoke(self, fn, arg):
        fn(arg)

    def _show_error(self, e: Exception) -> None:
        self.toast.emit(str(e), "error")

    # ---------- жизненный цикл ----------

    def startup(self, after_update: bool = False, update_failed: bool = False, resume: bool = False) -> None:
        self._poll.start()
        self._dns_watch.start()
        self._xbox_timer.start()
        self._app_timer.start()
        self.refresh_states()
        self.refresh_dns()
        if after_update:
            self.notify.emit(f"FLEETHUB обновлён до версии {APP_VERSION}", "ok")
        elif update_failed:
            self.notify.emit("Обновление не удалось — работает прежняя версия. Подробности: data\\logs\\update.log",
                             "warn")
        if after_update or update_failed:
            QTimer.singleShot(15_000, selfupdate.cleanup)
        else:
            QTimer.singleShot(8000, lambda: self.check_app_update(silent=True))
        want_zapret = bool(resume or self.settings.get("launch_zapret")) and self.zapret.is_installed()
        self.warlink_running = self.warlink.is_running()
        # Открыт WarLink — обход не включаем сейчас, а ждём, пока WarLink закроют
        self.settings.set("warlink_resume_zapret", want_zapret and self.warlink_running)
        if self.warlink_running:
            if want_zapret:
                self.notify.emit("Открыт WarLink — обход FLEETHUB включится, когда вы его закроете", "info")
        elif resume and self.zapret.is_installed():
            QTimer.singleShot(300, self.start_zapret)       # обход работал до обновления — включаем снова
        elif self.settings.get("launch_zapret") and self.zapret.is_installed():
            if self.settings.get("autopick_on_start"):
                QTimer.singleShot(300, self.start_with_autopick)
            else:
                QTimer.singleShot(300, self.start_zapret)
        # Telegram-прокси отдельно не запускается: он включается вместе с обходом
        # Новые версии стратегий Flowseal и прокси — проверяем всегда (дальше каждые 6 часов)
        QTimer.singleShot(4000, lambda: self.check_updates(silent=True))
        if self.settings.get("dns_xbox_autoupdate"):
            QTimer.singleShot(20_000, lambda: self.xbox_autoupdate())
        QTimer.singleShot(60_000, self.dns_watch_tick)
        QTimer.singleShot(15_000, lambda: self.geohosts_update())

    def shutdown(self) -> None:
        self._poll.stop()
        self._dns_watch.stop()
        self._xbox_timer.stop()
        self._app_timer.stop()
        self._test_cancel.set()
        for stop in (self.zapret.stop, self.tg.stop):
            try:
                stop()
            except Exception:  # noqa: BLE001
                log.exception("Ошибка при остановке")

    def refresh_states(self) -> None:
        if self.zapret_busy or self.tg_busy or self.test_running:
            return

        def check():
            procs = self.zapret.running_processes()
            since = None
            if procs:
                try:
                    since = min(p.create_time() for p in procs)
                except Exception:  # noqa: BLE001
                    since = None
            wl = self.warlink.is_running()
            wl_tunnel = wl and self.warlink.tunnel_active()
            return bool(procs), since, self.tg.is_running(), self.zapret.foreign_bypass(), wl, wl_tunnel

        def apply(res):
            z, since, t, conflicts, wl, wl_tunnel = res
            if self.zapret_busy or self.tg_busy or self.test_running:
                return
            self._apply_warlink(wl, wl_tunnel)
            if wl and z:
                self._pause_for_warlink()   # WarLink открыли не из FLEETHUB
                return
            if z and not self.zapret_since:
                self.zapret_since = since
            if z != self.zapret_running:
                if self.zapret_running and not z:
                    if wl:   # при подключении WarLink сам закрывает наш winws
                        self.settings.set("warlink_resume_zapret", True)
                        self.notify.emit("WarLink подключился и выключил обход FLEETHUB. "
                                         "Включу его обратно, когда закроете WarLink", "info")
                    else:
                        self.toast.emit("Обход неожиданно остановился — подробности в «Логах»", "warn")
                self.zapret_running = z
                self.zapret_since = since if z else None
                self.zapretChanged.emit()
                if z:
                    self._auto_tg()
            if t != self.tg_running:
                self.tg_running = t
                self.tgChanged.emit()
            if conflicts != self.conflicts:
                self.conflicts = conflicts
                self.conflictsChanged.emit()
        self.run_bg(check, apply, lambda e: None)

    # ---------- zapret ----------

    @property
    def strategy(self) -> str:
        s = self.settings.get("zapret_strategy")
        names = self.zapret.strategies()
        if s not in names and names:
            s = "general.bat" if "general.bat" in names else names[0]
        return s

    def _set_zapret(self, running: bool | None = None, busy: bool | None = None) -> None:
        turned_on = False
        if running is not None:
            if running and not self.zapret_running:
                self.zapret_since = time.time()
                turned_on = True
            elif not running:
                self.zapret_since = None
            self.zapret_running = running
        if busy is not None:
            self.zapret_busy = busy
        self.zapretChanged.emit()
        if turned_on:
            self._auto_tg()   # обход включился — вместе с ним Telegram-прокси (если он включён)

    def start_zapret(self, strategy: str | None = None, force: bool = False) -> None:
        if self.zapret_busy:
            return
        if self._warlink_blocks():
            self.settings.set("warlink_resume_zapret", True)
            self.zapretChanged.emit()
            self.toast.emit("Пока открыт WarLink, обход FLEETHUB на паузе. Включу его, когда закроете WarLink", "info")
            return
        strategy = strategy or self.strategy
        self.zapret_error = ""
        self._set_zapret(busy=True)

        def done(_):
            self._set_zapret(running=True, busy=False)
            self.toast.emit(f"Обход включён · {strategy_label(strategy)}", "ok")

        def fail(e):
            self._set_zapret(running=self.zapret.is_running(), busy=False)
            if isinstance(e, ConflictError):
                self.conflict.emit(e.items, lambda: self.start_zapret(strategy, force=True))
                return
            self.zapret_error = str(e)
            self.toast.emit(str(e), "error")

        self.run_bg(lambda: self.zapret.start(strategy, force=force), done, fail)

    def stop_zapret(self) -> None:
        """Главная кнопка «выкл»: останавливает обход и Telegram-прокси."""
        if self.zapret_busy:
            return
        self._set_zapret(busy=True)
        if self.tg_running or self.tg.is_running():
            self.stop_tg(quiet=True)
        self.run_bg(self.zapret.stop,
                    lambda _: (self._set_zapret(running=False, busy=False), self.toast.emit("Обход выключен", "info")),
                    lambda e: (self._set_zapret(running=self.zapret.is_running(), busy=False), self._show_error(e)))

    def toggle_zapret(self) -> None:
        if self.zapret_paused:
            # Кнопка во время паузы — «не включать обход после WarLink»
            self.settings.set("warlink_resume_zapret", False)
            self.zapretChanged.emit()
            self.toast.emit("Обход не включится после закрытия WarLink", "info")
            return
        self.stop_zapret() if self.zapret_running else self.start_zapret()

    def select_strategy(self, name: str) -> None:
        self.settings.set("zapret_strategy", name)
        self.zapretChanged.emit()
        if self.zapret_running:
            self.start_zapret(name)

    def restart_zapret_if_running(self) -> None:
        if self.zapret_running:
            self.start_zapret()

    def stop_conflicts(self) -> None:
        self.run_bg(self.zapret.stop_foreign, lambda _: (self.toast.emit("Мешающие программы остановлены", "ok"),
                                                          self.refresh_states()))

    # ---------- проверка стратегий ----------

    def quick_check(self, done: Callable[[tester.Result], None]) -> None:
        targets = tester.load_targets(self.zapret.dir)
        self.run_bg(lambda: tester.run_checks(targets), done)

    def _save_result(self, name: str, res: tester.Result | None, error: str = "") -> dict:
        results = dict(self.settings.get("zapret_test_results") or {})
        entry = ({**res.to_dict(), "ts": time.time()} if res else
                 {"ok": 0, "total": 0, "error": error[:200], "ts": time.time()})
        results[name] = entry
        self.settings.set("zapret_test_results", results)
        return entry

    def _is_good(self, res: tester.Result) -> bool:
        """Стратегия работает: ≥ 90% проверок и ни одна группа сайтов не провалена целиком."""
        return res.ratio >= self.GOOD_RATIO and all(ok > 0 for ok, _ in res.groups.values())

    def start_with_autopick(self) -> None:
        """Запуск при старте программы: включить последнюю стратегию и проверить её.
        Если она справляется плохо — подобрать лучшую из всех и включить её."""
        if self.zapret_busy or self.test_running:
            return
        if self._warlink_blocks():
            self.settings.set("warlink_resume_zapret", True)
            self.zapretChanged.emit()
            return
        strategy = self.strategy
        targets = tester.load_targets(self.zapret.dir)
        self.autopick_stage = "check"
        self._set_zapret(busy=True)

        def work():
            foreign = self.zapret.foreign_bypass()
            if foreign:
                return "conflict", foreign
            try:
                self.zapret.start(strategy)
            except Exception as e:  # noqa: BLE001 — сломанная стратегия: сразу подбираем другую
                self._save_result(strategy, None, str(e))
                return "bad", None
            self.call_in_ui(lambda _: self._set_zapret(running=True))
            if not tester.wait_for_internet(90, self._test_cancel):
                return "nonet", None
            time.sleep(2)
            res = tester.run_checks(targets, self._test_cancel)
            self._save_result(strategy, res)
            return ("good" if self._is_good(res) else "bad"), res

        def done(out):
            status, data = out
            self.autopick_stage = ""
            self._set_zapret(running=self.zapret.is_running(), busy=False)
            label = strategy_label(strategy)
            if status == "conflict":
                self.notify.emit("Обход не включён: работает " + ", ".join(data) + ". Откройте FLEETHUB.", "warn")
                self.conflicts = data
                self.conflictsChanged.emit()
            elif status == "nonet":
                self.notify.emit(f"Обход включён ({label}). Интернета пока нет — проверку пропустил", "info")
            elif status == "good":
                self.toast.emit(f"Стратегия {label} работает: {data.ok} из {data.total} проверок, "
                                f"пинг {data.ms:.0f} мс", "ok")
            else:
                why = f"{data.ok} из {data.total}" if data else "не запустилась"
                self.notify.emit(f"Стратегия {label} справляется плохо ({why}) — подбираю лучшую…", "warn")
                self.run_strategy_test(self.zapret.strategies(), auto=True)

        def fail(e):
            self.autopick_stage = ""
            self._set_zapret(running=self.zapret.is_running(), busy=False)
            self._show_error(e)

        self.run_bg(work, done, fail)

    def run_strategy_test(self, strategies: list[str], auto: bool = False) -> None:
        """Включает по очереди каждую стратегию и проверяет сайты.
        В конце включает лучшую (если проверку не остановили вручную)."""
        if self.test_running or not strategies:
            return
        if self._warlink_blocks():
            self.toast.emit("Закройте WarLink — пока он открыт, стратегии FLEETHUB не проверить", "warn")
            return
        if self.zapret.foreign_bypass():
            self.conflict.emit(self.zapret.foreign_bypass(),
                               lambda: self.run_bg(self.zapret.stop_foreign,
                                                   lambda _: self.run_strategy_test(strategies, auto)))
            return
        self.test_running = True
        self.autopick_stage = "pick"
        self._test_cancel.clear()
        was_running = self.zapret_running
        previous = self.strategy
        targets = tester.load_targets(self.zapret.dir)
        started = time.time()

        def work():
            total = len(strategies)
            if not tester.internet_ok():
                raise RuntimeError("Нет интернета — проверять стратегии бессмысленно")
            for i, name in enumerate(strategies):
                if self._test_cancel.is_set():
                    break
                self.testProgress.emit({"index": i, "total": total, "name": name, "stage": "run"})
                try:
                    self.zapret.start(name, force=True)
                    time.sleep(2)
                    entry = self._save_result(name, tester.run_checks(targets, self._test_cancel))
                except Exception as e:  # noqa: BLE001
                    entry = self._save_result(name, None, str(e))
                if self._test_cancel.is_set():
                    break
                self.testProgress.emit({"index": i + 1, "total": total, "name": name, "stage": "result",
                                        "result": entry})
            cancelled = self._test_cancel.is_set()
            best = None if cancelled else self.best_strategy(since=started)
            self.zapret.stop()
            chosen = best or (previous if was_running else None)
            if best:
                self.settings.set("zapret_strategy", best)
            if chosen:
                try:
                    self.zapret.start(chosen, force=True)
                except Exception:  # noqa: BLE001
                    log.exception("Не удалось включить стратегию после проверки")
            return best, cancelled

        def finish(out):
            best, cancelled = out
            self.test_running = False
            self.autopick_stage = ""
            self._set_zapret(running=self.zapret.is_running(), busy=False)
            self.testProgress.emit({"stage": "done"})
            if cancelled:
                self.toast.emit("Проверка остановлена", "info")
            elif best:
                r = (self.settings.get("zapret_test_results") or {}).get(best, {})
                ping = f", пинг {r['ms']} мс" if r.get("ms") else ""
                self.notify.emit(f"Подобрана стратегия {strategy_label(best)}: "
                                 f"{r.get('ok', 0)} из {r.get('total', 0)} проверок{ping}", "ok")
            else:
                self.notify.emit("Ни одна стратегия не прошла проверку — попробуйте обновить Flowseal", "warn")

        def fail(e):
            self.test_running = False
            self.autopick_stage = ""
            self._set_zapret(running=self.zapret.is_running(), busy=False)
            self.testProgress.emit({"stage": "done"})
            self._show_error(e)

        self.zapretChanged.emit()
        self.run_bg(work, finish, fail)

    def cancel_test(self) -> None:
        self._test_cancel.set()

    def best_strategy(self, since: float = 0.0) -> str | None:
        """Лучшая по результатам проверок: среди стратегий с самым высоким счётом
        (например, все 36/36) — та, у которой самый низкий пинг (время ответа сайтов).
        При одинаковом пинге — текущая, затем избранная."""
        results = self.settings.get("zapret_test_results") or {}
        favs = set(self.settings.get("zapret_favorites") or [])
        current = self.settings.get("zapret_strategy")
        candidates = []
        for name in self.zapret.strategies():
            r = results.get(name)
            if not r or not r.get("total") or not r.get("ok") or r.get("ts", 0) < since:
                continue
            candidates.append((name, round(r["ok"] / r["total"], 3), r.get("ms") or 99_999))
        if not candidates:
            return None
        top = max(ratio for _, ratio, _ in candidates)
        leaders = [(ms, name != current, name not in favs, name) for name, ratio, ms in candidates if ratio == top]
        return min(leaders)[-1]

    # ---------- Telegram ----------

    def _set_tg(self, running: bool | None = None, busy: bool | None = None) -> None:
        if running is not None:
            self.tg_running = running
        if busy is not None:
            self.tg_busy = busy
        self.tgChanged.emit()

    # Тумблер Telegram — это «использовать прокси». Сам прокси работает вместе с обходом:
    # включается главной кнопкой и выключается ею же.

    @property
    def tg_enabled(self) -> bool:
        return bool(self.settings.get("tg_enabled"))

    def set_tg_enabled(self, on: bool) -> None:
        self.settings.set("tg_enabled", on)
        self.tgChanged.emit()
        if on and (self.zapret_running or self.zapret_busy):
            self.start_tg()
        elif not on and (self.tg_running or self.tg_busy):
            self.stop_tg()
        elif on:
            self.toast.emit("Telegram-прокси включится вместе с обходом", "info")

    def _auto_tg(self) -> None:
        if self.tg_enabled and self.tg.is_installed() and not self.tg_running and not self.tg_busy:
            self.start_tg(quiet=True)

    def start_tg(self, quiet: bool = False) -> None:
        if self.tg_busy:
            return
        self.tg_error = ""
        self._set_tg(busy=True)

        def done(_):
            self._set_tg(running=True, busy=False)
            if not quiet:
                self.toast.emit("Telegram-прокси включён", "ok")

        def fail(e):
            self.tg_error = str(e)
            self._set_tg(running=self.tg.is_running(), busy=False)
            self._show_error(e)
        self.run_bg(self.tg.start, done, fail)

    def stop_tg(self, quiet: bool = False) -> None:
        self.tg_error = ""
        self._set_tg(busy=True)
        self.run_bg(self.tg.stop,
                    lambda _: (self._set_tg(running=False, busy=False),
                               None if quiet else self.toast.emit("Telegram-прокси выключен", "info")),
                    lambda e: (self._set_tg(running=self.tg.is_running(), busy=False), self._show_error(e)))

    def toggle_tg(self) -> None:
        self.set_tg_enabled(not self.tg_enabled)

    def restart_tg(self) -> None:
        if not self.tg_running:
            return
        self._set_tg(busy=True)

        def work():
            self.tg.stop()
            time.sleep(0.5)
            self.tg.start()
        self.run_bg(work,
                    lambda _: (self._set_tg(running=True, busy=False), self.toast.emit("Прокси перезапущен", "ok")),
                    lambda e: (self._set_tg(running=self.tg.is_running(), busy=False), self._show_error(e)))

    # ---------- WarLink ----------
    # Пока WarLink открыт, наш обход на паузе: при подключении WarLink сам закрывает winws,
    # а два обхода сразу мешают друг другу. Когда WarLink закроют — обход включится обратно.

    @property
    def zapret_paused(self) -> bool:
        """Обход ждёт закрытия WarLink, чтобы включиться."""
        return self.warlink_running and bool(self.settings.get("warlink_resume_zapret"))

    def _warlink_blocks(self) -> bool:
        if not self.warlink_running and self.warlink.is_running():
            self.warlink_running = True
            self.warlinkChanged.emit()
        return self.warlink_running

    def _apply_warlink(self, running: bool, tunnel: bool) -> None:
        if running:
            self._warlink_gone = 0
            if (running, tunnel) != (self.warlink_running, self.warlink_tunnel):
                self.warlink_running, self.warlink_tunnel = True, tunnel
                self.warlinkChanged.emit()
                self.zapretChanged.emit()
            return
        if not self.warlink_running:
            return
        # После самообновления WarLink перезапускается — даём ему несколько секунд
        self._warlink_gone += 1
        if self._warlink_gone < 3:
            return
        self._warlink_gone = 0
        self.warlink_running = self.warlink_tunnel = False
        self.warlinkChanged.emit()
        self.zapretChanged.emit()
        if self.settings.get("warlink_resume_zapret"):
            self.settings.set("warlink_resume_zapret", False)
            if self.zapret.is_installed() and not self.zapret_running:
                self.notify.emit("WarLink закрыт — включаю обход FLEETHUB обратно", "info")
                self.start_zapret()

    def _pause_for_warlink(self) -> None:
        """WarLink открыли не из FLEETHUB, а наш обход работает — ставим его на паузу."""
        if self.zapret_busy or self.test_running:
            return
        self.settings.set("warlink_resume_zapret", True)
        self._set_zapret(busy=True)

        def done(_):
            self._set_zapret(running=False, busy=False)
            self.notify.emit("Открыт WarLink — обход FLEETHUB на паузе. Включится сам, когда закроете WarLink", "info")
        self.run_bg(self.zapret.stop, done,
                    lambda e: (self._set_zapret(running=self.zapret.is_running(), busy=False), self._show_error(e)))

    def launch_warlink(self) -> None:
        """Открыть WarLink (при первом запуске — скачать). Наш обход встаёт на паузу."""
        if "warlink" in self.download:
            return
        if not self.warlink.is_installed():
            self.update_warlink(then_launch=True)
            return
        if self.zapret_busy or self.test_running:
            self.toast.emit("Секунду — обход сейчас включается или проверяется", "info")
            return
        pause = self.zapret_running
        strategy = self.strategy
        if pause:
            self._set_zapret(busy=True)

        def work():
            if pause:
                self.zapret.stop()
            try:
                self.warlink.launch()
            except Exception:
                if pause:   # WarLink не открылся — возвращаем обход как было
                    self.zapret.start(strategy, force=True)
                raise

        def done(_):
            self.warlink_running = True
            self._warlink_gone = 0
            if pause:
                self.settings.set("warlink_resume_zapret", True)
                self._set_zapret(running=False, busy=False)
                self.toast.emit("Открываю WarLink. Обход FLEETHUB на паузе — включится сам, когда закроете WarLink",
                                "info")
            else:
                self.toast.emit("Открываю WarLink…", "info")
            self.warlinkChanged.emit()
            self.zapretChanged.emit()

        def fail(e):
            if pause:
                self._set_zapret(running=self.zapret.is_running(), busy=False)
            self._show_error(e)
        self.run_bg(work, done, fail)

    def update_warlink(self, auto: bool = False, then_launch: bool = False) -> None:
        """Скачать WarLink.exe из релизов автора: первая установка или новая версия."""
        if "warlink" in self.download:
            return
        installed = self.warlink.is_installed()
        old_version = self.warlink.version()
        if installed and self.warlink.running_processes(ours=True):
            if not auto:
                self.toast.emit("Закройте WarLink и повторите: пока он открыт, файл занят. "
                                "Впрочем, при следующем запуске WarLink обновится и сам", "warn")
            return
        self.download["warlink"] = 0.0
        self.updatesChanged.emit()
        self.warlinkChanged.emit()

        def done(ver):
            self.download.pop("warlink", None)
            self.latest.setdefault("warlink", ver)
            self.updatesChanged.emit()
            self.warlinkChanged.emit()
            if not installed:
                self.toast.emit(f"WarLink {ver} установлен", "ok")
            elif auto:
                self.notify.emit(f"WarLink обновился сам: {old_version} → {ver}", "ok")
            else:
                self.toast.emit(f"WarLink обновлён до {ver}", "ok")
            if then_launch:
                self.launch_warlink()

        def fail(e):
            self.download.pop("warlink", None)
            self.updatesChanged.emit()
            self.warlinkChanged.emit()
            if auto:
                log.warning("Автообновление WarLink не удалось: %s", e)
            else:
                self._show_error(e)
        self.run_bg(lambda: self.warlink.download_and_install(progress=self._progress("warlink")), done, fail)

    # ---------- DNS ----------

    def refresh_dns(self) -> None:
        def work():
            adapters = self.dns.adapters()
            return adapters, self.dns.active_profile_id(adapters)

        def done(res):
            self.dns_adapters, self.dns_active = res
            self.dnsChanged.emit()
        self.run_bg(work, done, lambda e: log.warning("DNS: %s", e))

    def _dns_action(self, fn: Callable[[], Any], message: str | Callable[[Any], str]) -> None:
        if self.dns_busy:
            return
        self.dns_busy = True
        self.dnsChanged.emit()

        def done(res):
            self.dns_busy = False
            self._dns_dead = ""
            text = message(res) if callable(message) else message
            self.toast.emit(text, "warn" if isinstance(res, dict) and res.get("doh_blocked") else "ok")
            self.refresh_dns()

        def fail(e):
            self.dns_busy = False
            self.dnsChanged.emit()
            self._show_error(e)
        self.run_bg(fn, done, fail)

    def apply_dns(self, profile_id: str) -> None:
        def message(res: dict) -> str:
            text = f"DNS: {res['profile']['name']}"
            if res["doh"]:
                text += " · зашифрован (DoH)"
            elif res["doh_blocked"]:
                text += " · DoH у провайдера не проходит, поставил без шифрования"
            if res["v6_skipped"]:
                text += " · только IPv4: IPv6 в сети нет"
            return text
        self._dns_action(lambda: self.dns.apply(profile_id), message)

    def dns_auto(self) -> None:
        self._dns_action(self.dns.set_auto, "DNS: автоматически (от роутера)")

    def dns_restore(self) -> None:
        self._dns_action(self.dns.restore, "DNS: вернул исходные настройки")

    def ping_dns(self) -> None:
        def done(res):
            self.dns_ping, self.dns_plain, self.dns_ai = res["ping"], res["plain"], res["ai"]
            self.dnsChanged.emit()
        self.run_bg(self.dns.check_all, done)

    # ---------- сервисы через hosts ----------

    def geohosts_update(self, force: bool = False) -> None:
        """Сверить список GeoHideDNS (раз в 6 часов или по кнопке) и обновить hosts.
        Пока функция выключена, список не качаем — кроме нажатия «Обновить»."""
        if self.geohosts_busy or not (force or self.geohosts.enabled):
            return
        self.geohosts_busy = True
        self.dnsChanged.emit()

        def done(res):
            self.geohosts_busy = False
            updated, changed = res
            if force:
                self.toast.emit(f"Список GeoHideDNS {'обновлён' if changed else 'уже свежий'}"
                                + (f" (от {updated})" if updated else ""), "ok")
            self.dnsChanged.emit()

        def fail(e):
            self.geohosts_busy = False
            self.dnsChanged.emit()
            log.warning("GeoHideDNS: %s", e)
            if force:
                self._show_error(e)
        self.run_bg(lambda: self.geohosts.update(force), done, fail)

    def set_geohosts(self, enabled: bool | None = None, services: list[str] | None = None) -> None:
        """Включить/выключить сервисы через hosts или сменить выбор — и сразу переписать hosts."""
        if enabled is not None:
            self.settings.set("geohosts_enabled", enabled)
        if services is not None:
            self.settings.set("geohosts_services", services)
        self.geohosts_busy = True
        self.dnsChanged.emit()

        def work():
            if self.geohosts.enabled and not self.geohosts.cached()[1]:
                self.geohosts.download()
            return self.geohosts.apply()

        def done(count):
            self.geohosts_busy = False
            if not self.geohosts.enabled:
                self.toast.emit("Сервисы через hosts выключены, записи убраны", "ok")
            elif count:
                self.toast.emit(f"Сервисы через hosts: {len(self.geohosts.selected)} шт., записей в hosts: {count}",
                                "ok")
            else:
                self.toast.emit("Включено, но сервисы не выбраны", "info")
            self.dnsChanged.emit()

        def fail(e):
            self.geohosts_busy = False
            self.dnsChanged.emit()
            self._show_error(e)
        self.run_bg(work, done, fail)

    def clear_hosts(self, everything: bool) -> None:
        """Удалить записи из hosts: только блок FLEETHUB или все (останется стандартный файл Windows).
        Прежний файл — копией в data/backups. Записей FLEETHUB в обоих случаях не остаётся,
        поэтому «Сервисы через hosts» выключаются."""
        self.geohosts_busy = True
        self.dnsChanged.emit()

        def work():
            if everything:
                backup = system.hosts_reset(paths.BACKUPS)
            else:
                backup = system.hosts_backup(paths.BACKUPS)
                geohosts.remove()
            self.settings.set("geohosts_enabled", False)
            return backup

        def done(backup):
            self.geohosts_busy = False
            what = "Все записи hosts удалены" if everything else "Записи FLEETHUB удалены из hosts"
            self.toast.emit(f"{what}. Копия: data\\backups\\{backup.name}", "ok")
            self.dnsChanged.emit()

        def fail(e):
            self.geohosts_busy = False
            self.dnsChanged.emit()
            self._show_error(e)
        self.run_bg(work, done, fail)

    def restore_hosts(self) -> None:
        """Вернуть hosts из последней копии, сделанной кнопкой «Очистить». Копия после этого не нужна."""
        backups = system.hosts_backups(paths.BACKUPS)
        if not backups:
            return
        self.geohosts_busy = True
        self.dnsChanged.emit()

        def work():
            text = system.hosts_restore(backups[0])
            backups[0].unlink()
            # Если в копии был блок программы — значит, сервисы через hosts тогда были включены
            self.settings.set("geohosts_enabled", geohosts.BEGIN in text or geohosts.LEGACY_BEGIN in text)

        def done(_):
            self.geohosts_busy = False
            self.toast.emit("hosts возвращён из копии", "ok")
            self.dnsChanged.emit()

        def fail(e):
            self.geohosts_busy = False
            self.dnsChanged.emit()
            self._show_error(e)
        self.run_bg(work, done, fail)

    # ---------- автоматика DNS ----------

    def xbox_autoupdate(self, manual: bool = False) -> None:
        """Сверить адреса Xbox DNS с сайтом. Если сменились — обновить профиль
        и, если Xbox сейчас активен, применить."""
        if not manual and not self.settings.get("dns_xbox_autoupdate"):
            return

        def work():
            v4, v6 = DnsService.fetch_xbox_site()
            prof = self.dns.get_profile("xbox")
            if not prof:
                return None
            if set(v4) == set(prof.get("ipv4") or []) and set(v6) == set(prof.get("ipv6") or []):
                return "same", prof
            prof.update({"ipv4": v4, "ipv6": v6})
            self.dns.upsert_profile(prof)
            if self.dns_active == "xbox":
                self.dns.apply("xbox")
                return "applied", prof
            return "updated", prof

        def done(res):
            if not res:
                return
            status, prof = res
            addrs = ", ".join(prof["ipv4"])
            if status == "applied":
                self.notify.emit(f"Xbox DNS сменил адреса ({addrs}) — профиль обновлён и применён", "ok")
            elif status == "updated":
                self.notify.emit(f"Xbox DNS сменил адреса ({addrs}) — профиль обновлён", "info")
            elif manual:
                self.toast.emit("На сайте те же адреса, что сохранены", "ok")
            self.refresh_dns()
            self.ping_dns()

        def fail(e):
            log.warning("Xbox DNS: не удалось сверить адреса: %s", e)
            if manual:
                self._show_error(e)
        self.run_bg(work, done, fail)

    def dns_watch_tick(self) -> None:
        """Раз в 5 минут: отвечает ли выбранный DNS. Если нет две проверки подряд — сообщить.
        Сам ничего не переключает: DNS выбирают вручную."""
        if self.dns_busy or not self.settings.get("dns_watch"):
            return
        prof = self.dns.get_profile(self.dns_active)
        if not prof:
            return
        # Профиль мог встать без шифрования (провайдер режет DoH) — проверяем тем же путём
        doh = bool(self.dns_adapters and self.dns_adapters[0].doh)

        def work():
            if self.dns.alive(prof, doh):
                return "ok"
            # Может, пропал весь интернет, а не DNS — тогда молчим
            return "dead" if tester.internet_ok() else None

        def done(status):
            if status == "ok":
                self._dns_fail = 0
                self._dns_dead = ""
            elif status == "dead":
                self._dns_fail += 1
                # две проверки подряд (10 минут) — не случайный сбой; сообщаем один раз за сбой
                if self._dns_fail >= 2 and self._dns_dead != prof["id"]:
                    self._dns_dead = prof["id"]
                    self.notify.emit(f"{prof['name']} перестал отвечать. Выберите другой DNS в разделе DNS", "warn")
                self.ping_dns()

        self.run_bg(work, done, lambda e: log.warning("Слежение за DNS: %s", e))

    # ---------- обновления ----------

    def check_updates(self, silent: bool = False) -> None:
        def work():
            latest = {}
            services = [("zapret", self.zapret), ("tg", self.tg)]
            if self.warlink.is_installed():
                services.append(("warlink", self.warlink))
            for key, svc in services:
                try:
                    latest[key] = svc.latest_version()
                except Exception as e:  # noqa: BLE001
                    log.warning("Проверка обновлений %s: %s", key, e)
            return latest

        def done(latest):
            self.latest = latest
            self.updatesChanged.emit()
            self.warlinkChanged.emit()
            # WarLink обновляется и сам при каждом запуске, поэтому о нём не напоминаем:
            # новая версия видна в разделе «Игры», а с автообновлением ставится сама
            if (self.update_available("warlink") and self.settings.get("components_autoupdate")
                    and not self.warlink.running_processes(ours=True)):
                self.update_warlink(auto=True)
            news = [n for n, k, svc in (("стратегии Flowseal", "zapret", self.zapret), ("TG WS Proxy", "tg", self.tg))
                    if self.update_available(k)]
            if news and self.settings.get("components_autoupdate"):
                # Новые версии компонентов ставятся сами — не ждём обновления FLEETHUB
                busy = False
                if self.update_available("zapret"):
                    if self.test_running or self.zapret_busy:
                        busy = True
                    else:
                        self.update_zapret(auto=True)
                if self.update_available("tg"):
                    if self.tg_busy:
                        busy = True
                    else:
                        self.update_tg(auto=True)
                if busy:   # идёт подбор стратегии или запуск — попробуем чуть позже
                    QTimer.singleShot(5 * 60 * 1000, lambda: self.check_updates(silent=True))
            elif news:
                self.toast.emit("Есть обновления: " + ", ".join(news), "info")
            elif not silent and self.update_available("warlink") and "warlink" not in self.download:
                self.toast.emit(f"Есть обновление: WarLink {self.latest['warlink']}", "info")
            elif not silent:
                self.toast.emit("Всё актуально" if latest else "Не удалось проверить обновления", "ok" if latest else "warn")
        self.run_bg(work, done)

    def update_available(self, key: str) -> bool:
        svc = {"zapret": self.zapret, "tg": self.tg, "warlink": self.warlink}[key]
        if key == "warlink" and not svc.is_installed():
            return False
        latest, current = self.latest.get(key), svc.version()
        if latest and self.skipped_version(key) == latest:
            return False   # от этой версии откатились или она не подошла — ждём следующую
        return bool(latest) and (not current or net.version_key(latest) > net.version_key(current))

    def skipped_version(self, key: str) -> str:
        entry = (self.settings.get("components_skip") or {}).get(key) or {}
        # «Не работает с этой FLEETHUB» действует только до обновления самой программы
        if entry.get("app") and entry["app"] != APP_VERSION:
            return ""
        return entry.get("version", "")

    def _set_skip(self, key: str, version: str, this_app_only: bool = False) -> None:
        skip = dict(self.settings.get("components_skip") or {})
        if version:
            skip[key] = {"version": version, "app": APP_VERSION if this_app_only else ""}
        else:
            skip.pop(key, None)
        self.settings.set("components_skip", skip)

    def _progress(self, key: str):
        def cb(done, total):
            value = done / total if total else -1
            if abs(value - self.download.get(key, 0)) > 0.02 or value in (-1, 1):
                self.download[key] = value
                self.call_in_ui(lambda _: self.updatesChanged.emit())
        return cb

    def update_zapret(self, auto: bool = False) -> None:
        if "zapret" in self.download:
            return
        was_running = self.zapret_running
        old_version = self.zapret.version()
        self.download["zapret"] = 0.0
        self._set_zapret(busy=True)
        self.updatesChanged.emit()

        def work():
            ver = self.zapret.download_and_install(progress=self._progress("zapret"))
            if was_running:
                self.zapret.start(self.strategy, force=True)
            return ver

        def done(ver):
            self.download.pop("zapret", None)
            self._set_skip("zapret", "")
            self._set_zapret(running=self.zapret.is_running(), busy=False)
            self.updatesChanged.emit()
            self.zapretChanged.emit()
            if auto:
                self.notify.emit(f"Стратегии Flowseal обновились сами: {old_version} → {ver}. "
                                 f"Если стало хуже — «Стратегии» → «Откатить»", "ok")
            else:
                self.toast.emit(f"Стратегии Flowseal обновлены до {ver}", "ok")

        def fail(e):
            self.download.pop("zapret", None)
            self._set_zapret(running=self.zapret.is_running(), busy=False)
            self.updatesChanged.emit()
            if auto:
                log.warning("Автообновление стратегий Flowseal не удалось: %s", e)
            else:
                self._show_error(e)
        self.run_bg(work, done, fail)

    def update_tg(self, auto: bool = False) -> None:
        if "tg" in self.download:
            return
        old_version = self.tg.version()
        self.download["tg"] = 0.0
        self._set_tg(busy=True)
        self.updatesChanged.emit()

        def done(ver):
            self.download.pop("tg", None)
            self._set_skip("tg", "")
            self._set_tg(running=self.tg.is_running(), busy=False)
            self.updatesChanged.emit()
            if auto:
                self.notify.emit(f"TG WS Proxy обновился сам: {old_version} → {ver}", "ok")
            else:
                self.toast.emit(f"TG WS Proxy обновлён до {ver}", "ok")

        def fail(e):
            self.download.pop("tg", None)
            self._set_tg(running=self.tg.is_running(), busy=False)
            if isinstance(e, TgProxyIncompatible) and self.latest.get("tg"):
                self._set_skip("tg", self.latest["tg"], this_app_only=True)
                self.notify.emit(str(e), "warn")
            elif auto:
                log.warning("Автообновление TG WS Proxy не удалось: %s", e)
            else:
                self._show_error(e)
            self.updatesChanged.emit()
        self.run_bg(lambda: self.tg.download_and_install(progress=self._progress("tg")), done, fail)

    # ---------- другие версии компонентов (откат) ----------

    def _component(self, key: str):
        return {"zapret": (self.zapret, zapret_version), "tg": (self.tg, tg_version)}[key]

    def saved_versions(self, key: str) -> list[tuple[str, Path]]:
        """Резервные копии на диске (новые первыми): ставятся мгновенно и без интернета."""
        svc, read = self._component(key)
        current, seen, out = svc.version(), set(), []
        for folder in svc.backups():
            ver = read(folder)
            if ver and ver != current and ver not in seen:
                seen.add(ver)
                out.append((ver, folder))
        return out

    def fetch_release_tags(self, key: str, done: Callable[[list[str]], None],
                           fail: Callable[[Exception], None]) -> None:
        svc, _ = self._component(key)
        self.run_bg(svc.release_tags, done, fail)

    def install_component_version(self, key: str, version: str, tag: str = "", backup: Path | None = None) -> None:
        """Поставить выбранную версию: из резервной копии или с GitHub (по тегу)."""
        svc, _ = self._component(key)
        if key in self.download or (self.zapret_busy if key == "zapret" else self.tg_busy):
            return
        old = svc.version()
        was_running = self.zapret_running
        name = "стратегии Flowseal" if key == "zapret" else "TG WS Proxy"
        if key == "zapret":
            self._set_zapret(busy=True)
        else:
            self._set_tg(busy=True)
        if not backup:
            self.download[key] = 0.0
        self.updatesChanged.emit()

        def work():
            ver = svc.restore_backup(backup) if backup else svc.download_and_install(tag, progress=self._progress(key))
            if key == "zapret" and was_running:
                self.zapret.start(self.strategy, force=True)
            return ver

        def finish():
            self.download.pop(key, None)
            if key == "zapret":
                self._set_zapret(running=self.zapret.is_running(), busy=False)
                self.zapretChanged.emit()
            else:
                self._set_tg(running=self.tg.is_running(), busy=False)
            self.updatesChanged.emit()

        def done(ver):
            # Откатились — не предлагаем снова ту версию, с которой ушли (и не ставим её автообновлением).
            # Когда выйдет ещё более новая, предложим её как обычно.
            newest = max([v for v in (old, self.latest.get(key)) if v], key=net.version_key, default="")
            if newest and net.version_key(ver) < net.version_key(newest):
                self._set_skip(key, newest)
            else:
                self._set_skip(key, "")
            finish()
            self.toast.emit(f"Установлены {name} {ver}", "ok")

        def fail(e):
            finish()
            self._show_error(e)
        self.run_bg(work, done, fail)

    # ---------- обновление самой программы ----------

    def check_app_update(self, silent: bool = True) -> None:
        if not selfupdate.supported():
            if not silent:
                self.toast.emit("Обновление программы работает только в собранной версии", "info")
            return

        def done(manifest):
            self.app_update = manifest
            self.updatesChanged.emit()
            if manifest:
                version = str(manifest["version"])
                if silent and self.settings.get("app_update_notified") != version:
                    self.settings.set("app_update_notified", version)
                    self.notify.emit(f"Доступна новая версия FLEETHUB {version}", "info")
                elif not silent:
                    self.toast.emit(f"Доступна версия {version}", "info")
            elif not silent:
                self.toast.emit(f"У вас последняя версия FLEETHUB ({APP_VERSION})", "ok")

        def fail(e):
            log.warning("Проверка обновления программы: %s", e)
            if not silent:
                self.toast.emit("Не удалось проверить обновление программы", "warn")
        self.run_bg(selfupdate.check, done, fail)

    def install_app_update(self) -> None:
        """Скачать новую версию, закрыться и дать ей установиться (обход включится обратно)."""
        manifest = self.app_update
        if not manifest or "app" in self.download:
            return
        resume = self.zapret_running
        self.download["app"] = 0.0
        self.updatesChanged.emit()

        def done(stage):
            self.download.pop("app", None)
            self.toast.emit("Устанавливаю обновление — программа перезапустится", "info")
            selfupdate.launch_apply(stage, resume)
            QTimer.singleShot(400, self.quitRequested.emit)

        def fail(e):
            self.download.pop("app", None)
            self.updatesChanged.emit()
            self._show_error(e)
        self.run_bg(lambda: selfupdate.download(manifest, progress=self._progress("app")), done, fail)

    def update_ipset(self) -> None:
        self.run_bg(self.zapret.update_ipset,
                    lambda n: self.toast.emit(f"IPSet-список обновлён: {n} адресов", "ok"))

    # ---------- вшитые компоненты ----------

    def ensure_components(self) -> None:
        """При запуске: развернуть стратегии Flowseal и TG WS Proxy из программы, если их нет в data."""
        bundled.ensure_components(self.zapret, self.tg)

    def components_missing(self) -> bool:
        return not self.zapret.is_installed() or not self.tg.is_installed()

    def restore_components(self) -> None:
        """Кнопка «Восстановить»: скачать свежую версию с GitHub, а без интернета — поставить копию из программы."""
        if self.zapret_busy or self.tg_busy:
            return
        self._set_zapret(busy=True)

        def work():
            for key, svc in (("zapret", self.zapret), ("tg", self.tg)):
                if svc.is_installed():
                    continue
                try:
                    svc.download_and_install()
                except Exception as e:  # noqa: BLE001 — нет интернета или GitHub недоступен
                    log.warning("Восстановление %s с GitHub не удалось (%s) — ставлю копию из программы", key, e)
                    bundled.install_bundled(key, svc)

        def finish(ok: bool, e: Exception | None = None):
            self._set_zapret(running=self.zapret.is_running(), busy=False)
            self.tgChanged.emit()
            self.updatesChanged.emit()
            if not self.components_missing():
                self.toast.emit("Файлы обхода восстановлены", "ok")
            else:
                self.toast.emit("Не получилось восстановить файлы — похоже, их снова удаляет антивирус. "
                                "Добавьте папку FLEETHUB в исключения", "error")
        self.run_bg(work, lambda _: finish(True), lambda e: finish(False, e))
