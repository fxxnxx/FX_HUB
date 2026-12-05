"""Новогоднее оформление окна: снег поверх интерфейса."""
from __future__ import annotations

import math
import random

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget


class FestiveOverlay(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._flakes: list[dict] = []
        self._tick = 0
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.timeout.connect(self._advance)
        self._reset_flakes()

    def set_enabled(self, enabled: bool) -> None:
        self.setVisible(enabled)

    def _reset_flakes(self) -> None:
        rng = random.Random(2027)
        width, height = max(self.width(), 1), max(self.height(), 1)
        self._flakes = []
        for _ in range(max(36, min(68, width // 17))):
            radius = rng.uniform(0.7, 2.0)
            self._flakes.append({
                "x": rng.uniform(0, width),
                "y": rng.uniform(-height, height),
                "r": radius,
                "speed": rng.uniform(0.45, 1.25),
                "drift": rng.uniform(0.08, 0.28),
                "phase": rng.uniform(0, math.tau),
                "alpha": rng.randint(45, 120),
                "crystal": radius > 1.75 and rng.random() < 0.55,
            })

    def _advance(self) -> None:
        self._tick += 1
        width, height = self.width(), self.height()
        for flake in self._flakes:
            flake["y"] += flake["speed"]
            flake["x"] += math.sin(self._tick * 0.025 + flake["phase"]) * flake["drift"]
            if flake["y"] > height + 8:
                flake["y"] = -8
            if flake["x"] < -8:
                flake["x"] = width + 8
            elif flake["x"] > width + 8:
                flake["x"] = -8
        self.update()

    def _draw_snow(self, painter: QPainter) -> None:
        for flake in self._flakes:
            color = QColor(224, 239, 255, flake["alpha"])
            x, y, radius = flake["x"], flake["y"], flake["r"]
            if not flake["crystal"]:
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(QPointF(x, y), radius, radius)
                continue
            painter.setPen(QPen(color, 0.75, Qt.SolidLine, Qt.RoundCap))
            for angle in (0, math.pi / 3, 2 * math.pi / 3):
                dx, dy = math.cos(angle) * radius * 1.8, math.sin(angle) * radius * 1.8
                painter.drawLine(QPointF(x - dx, y - dy), QPointF(x + dx, y + dy))

    def paintEvent(self, _) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        self._draw_snow(painter)

    def resizeEvent(self, event) -> None:
        self._reset_flakes()
        super().resizeEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)
