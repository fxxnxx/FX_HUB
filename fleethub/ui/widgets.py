"""Элементы интерфейса FLEETHUB.

Основа раскладки — «группы» (как в настройках macOS): скруглённый блок, внутри
строки через тонкие разделители. Слева в строке название и пояснение,
справа — управление.
"""
from __future__ import annotations

import math
from typing import Callable

from PySide6.QtCore import (Property, QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, QUrl,
                            QVariantAnimation, Signal)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QComboBox, QDialog, QFrame, QGraphicsOpacityEffect,
                               QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from fleethub import system
from fleethub.ui import icons, theme


# ---------- базовые помощники ----------

def label(text: str = "", role: str | None = None, wrap: bool = False) -> QLabel:
    if role == "section":
        text = text.upper()
    lbl = QLabel(text)
    if role:
        lbl.setProperty("role", role)
    if role == "title":
        lbl.setFont(theme.font(22, QFont.DemiBold, tracking=-0.4))
    elif role == "hero":
        lbl.setFont(theme.font(30, QFont.DemiBold, tracking=-0.8))
    elif role == "section":
        lbl.setFont(theme.font(11, QFont.DemiBold, tracking=0.9))
    elif role in ("metric", "num"):
        lbl.setFont(theme.font(12, tabular=True))
    lbl.setWordWrap(wrap)
    if wrap:
        lbl.setMinimumWidth(10)
    return lbl


def button(text: str = "", kind: str | None = None, icon: str | None = None,
           on_click: Callable | None = None, tooltip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor)
    if kind:
        b.setProperty("kind", kind)
    if icon:
        color = {"primary": theme.BG, "accent": theme.on_accent, "danger": theme.ERR,
                 "ghost": theme.TEXT_2, "icon": theme.TEXT_2, "link": theme.TEXT_2}.get(kind or "", theme.TEXT)
        size = 15
        b.setIcon(icons.icon(icon, color, size))
        b.setIconSize(QSize(size, size))
    if on_click:
        b.clicked.connect(lambda *_: on_click())
    if tooltip:
        b.setToolTip(tooltip)
    return b


def open_link(url: str) -> None:
    """Открыть ссылку; t.me — сразу в приложении Telegram, если оно установлено."""
    QDesktopServices.openUrl(QUrl(system.telegram_link(url)))


def badge_label(text: str, tone: str = "") -> QLabel:
    """Маленькая плашка рядом с названием, например «БЕТА». tone="warn" — предупреждение."""
    b = label(text.upper(), "badge")
    if tone:
        b.setProperty("tone", tone)
    b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    return b


def repolish(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


def set_prop(w: QWidget, name: str, value) -> None:
    if w.property(name) != value:
        w.setProperty(name, value)
        repolish(w)


def _fill(lay, items) -> None:
    for it in items:
        if it is None:
            lay.addStretch(1)
        elif isinstance(it, int):
            lay.addSpacing(it)
        elif isinstance(it, QWidget):
            lay.addWidget(it)
        else:
            lay.addLayout(it)


def hbox(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QHBoxLayout:
    lay = QHBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    _fill(lay, items)
    return lay


def vbox(*items, spacing: int = 8, margins=(0, 0, 0, 0)) -> QVBoxLayout:
    lay = QVBoxLayout()
    lay.setSpacing(spacing)
    lay.setContentsMargins(*margins)
    _fill(lay, items)
    return lay


def clear_layout(lay) -> None:
    """Удалить всё содержимое раскладки, включая вложенные."""
    while lay.count():
        item = lay.takeAt(0)
        if item.widget():
            item.widget().hide()          # удалится чуть позже — пусть до этого не просвечивает
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())
            item.layout().deleteLater()


class NoWheelCombo(QComboBox):
    """Выпадающий список, который не переключается колесом мыши при прокрутке страницы."""

    def __init__(self):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def wheelEvent(self, e):
        e.ignore()


class IconLink(QPushButton):
    """Иконка-ссылка: приглушённая, при наведении светлеет; по клику открывает адрес."""

    def __init__(self, icon_name: str, url: str, tooltip: str, size: int = 16):
        super().__init__()
        self._name, self._size, self.url = icon_name, size, url
        self.setProperty("kind", "icon")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tooltip)
        self.setFixedSize(30, 30)
        self.setIconSize(QSize(size, size))
        self._paint(theme.TEXT_3)
        self.clicked.connect(self._open)

    def _paint(self, color: str) -> None:
        self.setIcon(icons.icon(self._name, color, self._size))

    def _open(self) -> None:
        open_link(self.url)

    def enterEvent(self, e):
        self._paint(theme.TEXT)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._paint(theme.TEXT_3)
        super().leaveEvent(e)


class IconLabel(QLabel):
    def __init__(self, name: str, color: str | None = None, size: int = 16):
        super().__init__()
        self._name, self._size = name, size
        self.setFixedSize(size, size)
        self.set_color(color or theme.TEXT_2)

    def set_color(self, color: str) -> None:
        self.setPixmap(icons.pixmap(self._name, color, self._size))


class Hairline(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("Hairline")


# ---------- группы и строки ----------

class Row(QFrame):
    """Строка группы: название и пояснение слева, управление справа."""

    def __init__(self, title: str = "", sub: str = "", *right: QWidget, icon: str | None = None,
                 hover: bool = False, min_height: int = 54):
        super().__init__()
        self.setObjectName("Row")
        if hover:
            self.setProperty("hover", True)
        self.setMinimumHeight(min_height)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 14, 10)
        lay.setSpacing(12)
        if icon:
            self.icon = IconLabel(icon, theme.TEXT_2, 16)
            lay.addWidget(self.icon, 0, Qt.AlignVCenter)
        self.title_lbl = label(title, "rowtitle")
        self.sub_lbl = label(sub, "sub", wrap=True)
        self.sub_lbl.setTextFormat(Qt.RichText)
        # Только скрывать: show() у виджета без родителя на миг создаёт отдельное окно
        if not sub:
            self.sub_lbl.hide()
        self.text = vbox(self.title_lbl, self.sub_lbl, spacing=2)
        self.text.setAlignment(Qt.AlignVCenter)
        lay.addLayout(self.text, 1)
        self.right = QHBoxLayout()
        self.right.setSpacing(8)
        _fill(self.right, right)   # виджеты, раскладки; число — отступ
        lay.addLayout(self.right)

    def set_title(self, text: str) -> None:
        self.title_lbl.setText(text)

    def add_badge(self, badge: QWidget) -> None:
        """Плашка справа от названия."""
        self.text.removeWidget(self.title_lbl)
        self.text.insertLayout(0, hbox(self.title_lbl, badge, None, spacing=8))

    def set_sub(self, text: str) -> None:
        self.sub_lbl.setText(text)
        self.sub_lbl.setVisible(bool(text))


class Group(QFrame):
    """Скруглённый блок со строками, разделёнными тонкими линиями."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Group")
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(0)
        self._count = 0

    def add(self, w: QWidget, separator: bool = True) -> QWidget:
        if self._count and separator:
            line = QWidget()
            ll = QHBoxLayout(line)
            ll.setContentsMargins(16, 0, 0, 0)
            ll.addWidget(Hairline())
            self.lay.addWidget(line)
        self.lay.addWidget(w)
        self._count += 1
        return w

    def clear(self) -> None:
        clear_layout(self.lay)
        self._count = 0


def section(title: str, *right: QWidget) -> QHBoxLayout:
    lay = hbox(label(title, "section"), None, *right, spacing=6, margins=(4, 6, 0, 0))
    lay.setAlignment(Qt.AlignBottom)
    return lay


class Page(QScrollArea):
    """Страница: заголовок, описание и центрированная колонка контента."""

    MAX_WIDTH = 860

    def __init__(self, title: str, desc: str = "", badge: str = ""):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer = QWidget()
        outer.setObjectName("Page")
        self.setWidget(outer)
        ol = QHBoxLayout(outer)
        ol.setContentsMargins(36, 30, 36, 36)
        column = QWidget()
        column.setMaximumWidth(self.MAX_WIDTH)
        ol.addWidget(column)
        self.body = QVBoxLayout(column)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(10)
        self.title = label(title, "title")
        self.desc = label(desc, "desc", wrap=True)
        if not desc:
            self.desc.hide()
        if title:
            head = hbox(self.title, badge_label(badge), spacing=10) if badge else self.title
            if badge:
                head.addStretch(1)
            self.body.addLayout(vbox(head, self.desc, spacing=4))
            self.body.addSpacing(10)

    def add_section(self, title: str, widget: QWidget, *right: QWidget) -> QWidget:
        self.body.addSpacing(8)
        self.body.addLayout(section(title, *right))
        self.body.addWidget(widget)
        return widget

    def on_show(self) -> None:
        """Страницу открыли."""

    def on_hide(self) -> None:
        """Ушли на другую страницу."""


# ---------- переключатель ----------

class ToggleSwitch(QAbstractButton):
    def __init__(self, checked: bool = False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(36, 20)
        self._pos = 1.0 if checked else 0.0
        # Анимируем своё свойство «knob» (положение кружка). Нельзя называть его «pos»:
        # это встроенное свойство Qt «положение виджета» — тумблер уезжал бы в угол.
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._animate)

    def _animate(self, on: bool) -> None:
        self._anim.stop()
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def set_silent(self, on: bool) -> None:
        self.blockSignals(True)
        self.setChecked(on)
        self.blockSignals(False)
        self._pos = 1.0 if on else 0.0
        self.update()

    def get_knob(self) -> float:
        return self._pos

    def set_knob(self, v: float) -> None:
        self._pos = v
        self.update()

    knob = Property(float, get_knob, set_knob)

    @staticmethod
    def _mix(a: QColor, b: QColor, t: float) -> QColor:
        return QColor(int(a.red() + (b.red() - a.red()) * t), int(a.green() + (b.green() - a.green()) * t),
                      int(a.blue() + (b.blue() - a.blue()) * t), int(a.alpha() + (b.alpha() - a.alpha()) * t))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self._pos
        track = self._mix(QColor(255, 255, 255, 34), QColor(theme.accent), t)
        knob = self._mix(QColor(theme.TEXT), QColor(theme.on_accent), t)
        if not self.isEnabled():
            track.setAlpha(int(track.alpha() * 0.45))
            knob.setAlpha(140)
        r = QRectF(0, 0, self.width(), self.height())
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 4
        x = 2 + (r.width() - d - 4) * t
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, 2, d, d))

    def sizeHint(self):
        return QSize(36, 20)


# ---------- сегменты ----------

class Segmented(QFrame):
    changed = Signal(str)

    def __init__(self, options: list[tuple[str, str]]):
        super().__init__()
        self.setObjectName("Segmented")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, text in options:
            b = QPushButton(text)
            b.setProperty("kind", "seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self.changed.emit(k))
            self.group.addButton(b)
            lay.addWidget(b)
            self.buttons[key] = b
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)

    def set_value(self, key: str) -> None:
        if key in self.buttons:
            self.buttons[key].setChecked(True)

    def value(self) -> str:
        return next((k for k, b in self.buttons.items() if b.isChecked()), "")


# ---------- индикаторы ----------

class StatusDot(QWidget):
    """Точка статуса; во включённом состоянии мягко «дышит»."""

    def __init__(self, size: int = 8):
        super().__init__()
        self._d = size
        self.setFixedSize(size + 8, size + 8)
        self._color = QColor(theme.TEXT_3)
        self._halo = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(2400)
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._on_anim)

    def _on_anim(self, v):
        self._halo = float(v)
        self.update()

    def set_state(self, color: str, pulse: bool = False) -> None:
        self._color = QColor(color)
        if pulse and self._anim.state() != QVariantAnimation.Running:
            self._anim.start()
        elif not pulse:
            self._anim.stop()
            self._halo = 0.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        if self._halo:
            halo = QColor(self._color)
            halo.setAlphaF(0.35 * (1 - self._halo))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            rr = self._d / 2 + 4 * self._halo
            p.drawEllipse(c, rr, rr)
        p.setPen(Qt.NoPen)
        p.setBrush(self._color)
        p.drawEllipse(c, self._d / 2, self._d / 2)


class ScoreBar(QWidget):
    """Мини-шкала результата проверки: доля пройденных проверок."""

    def __init__(self, width: int = 44):
        super().__init__()
        self.setFixedSize(width, 12)
        self.ratio: float | None = None

    def set_ratio(self, ratio: float | None) -> None:
        self.ratio = ratio
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, (self.height() - 4) / 2, self.width(), 4)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 22))
        p.drawRoundedRect(r, 2, 2)
        if self.ratio is None:
            return
        color = theme.OK if self.ratio >= 0.95 else theme.WARN if self.ratio >= 0.6 else theme.ERR
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(r.x(), r.y(), max(4.0, r.width() * self.ratio), r.height()), 2, 2)


def score_color(ratio: float) -> str:
    return theme.OK if ratio >= 0.95 else theme.WARN if ratio >= 0.6 else theme.ERR


class Notice(QFrame):
    """Тонкая плашка-предупреждение над контентом."""

    def __init__(self, kind: str = "warn"):
        super().__init__()
        self.setObjectName("Notice")
        self.setProperty("kind", kind)
        self.dot = StatusDot(7)
        self.dot.set_state(theme.WARN if kind == "warn" else theme.TEXT_2)
        self.text = label("", wrap=True)
        self.text.setTextFormat(Qt.RichText)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(6)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 8, 8)
        lay.setSpacing(10)
        lay.addWidget(self.dot, 0, Qt.AlignVCenter)
        lay.addWidget(self.text, 1)
        lay.addLayout(self.actions)
        self.hide()

    def show_message(self, text: str, *buttons: QPushButton) -> None:
        self.text.setText(text)
        clear_layout(self.actions)
        for b in buttons:
            self.actions.addWidget(b)
        self.show()


# ---------- кнопка питания ----------

class PowerButton(QAbstractButton):
    """Главная кнопка. Выключено — тёмный диск; включено — диск цвета акцента."""

    def __init__(self, size: int = 124):
        super().__init__()
        self._d = size
        self.setFixedSize(size + 52, size + 52)
        self.setCursor(Qt.PointingHandCursor)
        self.state = "off"               # off | busy | on
        self._on = 0.0                   # 0..1 — плавный переход во «включено»
        self._spin = 0.0
        self._breath = 0.0
        self._hover = False
        self._spinner = QTimer(self)
        self._spinner.setInterval(16)
        self._spinner.timeout.connect(self._tick)
        self._fade = QVariantAnimation(self)
        self._fade.setDuration(380)
        self._fade.setEasingCurve(QEasingCurve.OutCubic)
        self._fade.valueChanged.connect(self._set_on)
        self._breathe = QVariantAnimation(self)
        self._breathe.setStartValue(0.0)
        self._breathe.setKeyValueAt(0.5, 1.0)
        self._breathe.setEndValue(0.0)
        self._breathe.setDuration(3600)
        self._breathe.setLoopCount(-1)
        self._breathe.setEasingCurve(QEasingCurve.InOutSine)
        self._breathe.valueChanged.connect(self._set_breath)

    def _set_on(self, v):
        self._on = float(v)
        self.update()

    def _set_breath(self, v):
        self._breath = float(v)
        self.update()

    def _tick(self):
        self._spin = (self._spin + 4.2) % 360
        self.update()

    def set_state(self, state: str) -> None:
        if state == self.state:
            return
        self.state = state
        self._spinner.start() if state == "busy" else self._spinner.stop()
        self._breathe.start() if state == "on" else self._breathe.stop()
        self._fade.stop()
        self._fade.setStartValue(self._on)
        self._fade.setEndValue(1.0 if state == "on" else 0.0)
        self._fade.start()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def hitButton(self, pos):
        c = QPointF(self.width() / 2, self.height() / 2)
        return math.hypot(pos.x() - c.x(), pos.y() - c.y()) <= self._d / 2 + 4

    @staticmethod
    def _mix(a: QColor, b: QColor, t: float) -> QColor:
        return QColor(int(a.red() + (b.red() - a.red()) * t), int(a.green() + (b.green() - a.green()) * t),
                      int(a.blue() + (b.blue() - a.blue()) * t))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(self.width() / 2, self.height() / 2)
        r = self._d / 2 * (0.975 if self.isDown() else 1.0)
        accent = QColor(theme.accent)
        t = self._on

        # мягкий ореол во включённом состоянии
        if t > 0.01:
            aura = QRadialGradient(c, r + 24)
            col = QColor(accent)
            col.setAlphaF((0.12 + 0.06 * self._breath) * t)
            aura.setColorAt(r / (r + 24), col)
            end = QColor(accent)
            end.setAlphaF(0)
            aura.setColorAt(1.0, end)
            p.setPen(Qt.NoPen)
            p.setBrush(aura)
            p.drawEllipse(c, r + 24, r + 24)

        # диск
        top = self._mix(QColor(theme.SURFACE_3), accent.lighter(106), t)
        bottom = self._mix(QColor(theme.SURFACE_2), accent.darker(108), t)
        if self._hover and t < 0.5:
            top, bottom = top.lighter(112), bottom.lighter(110)
        grad = QLinearGradient(QPointF(c.x(), c.y() - r), QPointF(c.x(), c.y() + r))
        grad.setColorAt(0, top)
        grad.setColorAt(1, bottom)
        p.setBrush(grad)
        edge = QColor(255, 255, 255, int(22 + (18 if self._hover else 0) * (1 - t)))
        p.setPen(QPen(edge, 1))
        p.drawEllipse(c, r, r)

        # тонкая дуга загрузки
        if self.state == "busy":
            pen = QPen(accent, 2)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            rr = r + 7
            p.drawArc(QRectF(c.x() - rr, c.y() - rr, 2 * rr, 2 * rr), int(-self._spin * 16), 70 * 16)

        # значок питания
        off_glyph = QColor(theme.TEXT if self._hover or self.state == "busy" else theme.TEXT_2)
        glyph = self._mix(off_glyph, QColor(theme.on_accent), t)
        pen = QPen(glyph, max(2.4, r * 0.045))
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        ir = r * 0.30
        p.drawArc(QRectF(c.x() - ir, c.y() - ir + r * 0.03, 2 * ir, 2 * ir), 125 * 16, 290 * 16)
        p.drawLine(QPointF(c.x(), c.y() - ir - r * 0.06), QPointF(c.x(), c.y() - r * 0.02))


# ---------- уведомления ----------

class Toast(QFrame):
    COLORS = {"ok": theme.OK, "warn": theme.WARN, "error": theme.ERR}

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setObjectName("Toast")
        self.setStyleSheet(f"#Toast {{ background: {theme.SURFACE_3}; border: 1px solid {theme.HAIRLINE_2};"
                           f"border-radius: 10px; }}")
        self.dot = StatusDot(7)
        self.lbl = QLabel()
        self.lbl.setWordWrap(True)
        self.lbl.setMaximumWidth(440)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 9, 16, 9)
        lay.setSpacing(8)
        lay.addWidget(self.dot, 0, Qt.AlignVCenter)
        lay.addWidget(self.lbl)
        self.fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.fx)
        self.anim = QPropertyAnimation(self.fx, b"opacity", self)
        self.anim.setDuration(180)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._fade_out)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.timeout.connect(self.hide)
        self.hide()

    def show_toast(self, text: str, kind: str = "info") -> None:
        self.hide_timer.stop()
        self.dot.set_state(self.COLORS.get(kind, theme.TEXT_2))
        self.lbl.setText(text)
        self.adjustSize()
        self.reposition()
        was_visible = self.isVisible()
        self.raise_()
        self.show()
        self.anim.stop()
        self.anim.setStartValue(self.fx.opacity() if was_visible else 0.0)
        self.anim.setEndValue(1.0)
        self.anim.start()
        self.timer.start(4500 if kind == "error" else 2600)

    def reposition(self) -> None:
        par = self.parentWidget()
        offset = getattr(par, "content_offset", 0)
        self.move(offset + (par.width() - offset - self.width()) // 2, par.height() - self.height() - 22)

    def _fade_out(self):
        self.anim.stop()
        self.anim.setStartValue(1.0)
        self.anim.setEndValue(0.0)
        self.anim.start()
        self.hide_timer.start(200)


# ---------- диалоги ----------

class Dialog(QDialog):
    """Окно в стиле программы: заголовок, текст, кнопки справа."""

    def __init__(self, parent: QWidget | None, title: str, text: str = ""):
        super().__init__(parent)
        self.setWindowTitle("FLEETHUB")
        self.setMinimumWidth(420)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(24, 22, 24, 20)
        self.lay.setSpacing(8)
        t = QLabel(title)
        t.setFont(theme.font(16, QFont.DemiBold, tracking=-0.2))
        self.lay.addWidget(t)
        if text:
            body = label(text, "desc", wrap=True)
            body.setTextFormat(Qt.PlainText)
            self.lay.addWidget(body)
        self.content = QVBoxLayout()
        self.content.setSpacing(8)
        self.lay.addLayout(self.content)
        self.lay.addSpacing(10)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(8)
        self.buttons.addStretch(1)
        self.lay.addLayout(self.buttons)

    def add_button(self, text: str, kind: str | None, on_click: Callable) -> QPushButton:
        b = button(text, kind, on_click=on_click)
        self.buttons.addWidget(b)
        return b

    def showEvent(self, e):
        super().showEvent(e)
        from fleethub.ui.main_window import dark_title_bar
        dark_title_bar(self)


def confirm(parent: QWidget | None, title: str, text: str, ok: str, cancel: str = "Отмена",
            danger: bool = False) -> bool:
    dlg = Dialog(parent, title, text)
    dlg.add_button(cancel, "ghost", dlg.reject)
    b = dlg.add_button(ok, "danger" if danger else "primary", dlg.accept)
    b.setDefault(True)
    return dlg.exec() == QDialog.Accepted
