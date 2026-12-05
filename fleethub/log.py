"""Журнал программы: data/logs/fleethub.log."""
from __future__ import annotations

import logging
import logging.handlers

from fleethub import paths

log = logging.getLogger("fleethub")


def setup() -> None:
    paths.LOGS.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        paths.APP_LOG, maxBytes=1_000_000, backupCount=1, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%d.%m %H:%M:%S"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
