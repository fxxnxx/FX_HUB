"""Точка входа FLEETHUB.

Режимы запуска:
  FLEETHUB                 — обычный запуск с окном
  FLEETHUB --autostart     — запуск из автозагрузки Windows
  FLEETHUB --tg-proxy ...  — фоновый процесс Telegram-прокси (запускается самой программой)
  FLEETHUB --tg-proxy-check <папка> <файл>
                         — проверка, что версия прокси из папки запустится в этой сборке
  FLEETHUB --apply-update <папка> --pid N [--resume]
                         — новая версия ставит себя вместо старой (запускается обновлялкой)
  FLEETHUB --after-update / --update-failed [--resume]
                         — перезапуск после обновления; --resume снова включает обход
  FLEETHUB --no-elevate    — не запрашивать права администратора (для отладки интерфейса)
"""
from __future__ import annotations

import sys


def main() -> None:
    args = sys.argv[1:]

    if args and args[0] == "--tg-proxy":
        from fleethub.services.tgproxy import run_worker
        run_worker(args[1:])
        return

    if args and args[0] == "--tg-proxy-check":
        from fleethub.services.tgproxy import run_check
        run_check(args[1:])
        return

    if args and args[0] == "--apply-update":
        from fleethub.services.selfupdate import run_apply
        run_apply(args[1:])
        return

    from fleethub import log as logmod, paths, system
    paths.ensure_dirs()
    logmod.setup()

    if not system.is_admin() and "--no-elevate" not in args:
        if system.relaunch_as_admin(args):
            return
        _fatal("FLEETHUB нужны права администратора: без них zapret и смена DNS не работают.")
        return

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication

    from fleethub import APP_NAME, APP_VERSION
    from fleethub.config import Settings
    from fleethub.hub import Hub
    from fleethub.log import log
    from fleethub.services import autostart, migrate
    from fleethub.ui import theme
    from fleethub.ui.main_window import MainWindow

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)

    # Только одна копия: вторая просто показывает окно первой.
    # FLEETHUB_INSTANCE — только для проверок, чтобы тестовая копия не будила основную.
    import os
    instance = os.environ.get("FLEETHUB_INSTANCE") or os.environ.get("FX_HUB_INSTANCE", "")
    server_name = "FLEETHUB_single_instance" + instance
    legacy_server_name = "FX_HUB_single_instance" + instance
    for name in dict.fromkeys((server_name, legacy_server_name)):
        sock = QLocalSocket()
        sock.connectToServer(name)
        if sock.waitForConnected(300):
            sock.write(b"show")
            sock.flush()
            sock.waitForBytesWritten(300)
            return
    QLocalServer.removeServer(server_name)
    server = QLocalServer()
    server.listen(server_name)

    settings = Settings()
    if not settings.get("migrated_from_old_hub") and migrate.old_hub_exists():
        try:
            migrate.import_old_hub(settings)
        except Exception:  # noqa: BLE001
            log.exception("Импорт из Zapret Hub не удался")
    try:
        autostart.migrate_legacy()
    except Exception:  # noqa: BLE001
        log.exception("Перенос автозапуска FLEETHUB не удался")

    theme.load_fonts()
    theme.apply(app, settings.get("accent"))
    hub = Hub(settings)
    hub.ensure_components()    # стратегии и прокси вшиты в программу — разворачиваем до показа окна
    win = MainWindow(hub)

    def on_connection():
        conn = server.nextPendingConnection()
        if conn:
            conn.readyRead.connect(win.show_window)
    server.newConnection.connect(on_connection)

    # При автозапуске с Windows — сразу в трей; при ручном — по настройке
    hidden = "--autostart" in args or settings.get("start_minimized")
    if not hidden or "--show" in args:
        win.show()
    log.info("FLEETHUB %s запущен (админ: %s)", APP_VERSION, system.is_admin())
    hub.startup(after_update="--after-update" in args, update_failed="--update-failed" in args,
                resume="--resume" in args)
    app.aboutToQuit.connect(hub.shutdown)
    sys.exit(app.exec())


def _fatal(text: str) -> None:
    import ctypes
    ctypes.windll.user32.MessageBoxW(None, text, "FLEETHUB", 0x10)


if __name__ == "__main__":
    main()
