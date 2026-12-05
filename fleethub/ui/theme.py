"""Дизайн-система: цвета, шрифты, таблица стилей (QSS).

Принципы: нейтральный графит без синевы, иерархия за счёт типографики,
акцентный цвет — только для смысла («включено», фокус, переключатели),
главные кнопки — светлые, а не цветные.
"""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from fleethub import paths

ACCENTS = {
    "signal": ("Сигнал", "#C4F25A"),
    "mono": ("Моно", "#EDEDEF"),
    "amber": ("Янтарь", "#FF9F43"),
    "ice": ("Лёд", "#8FD3FF"),
    "mint": ("Мята", "#5CE1B0"),
    "rose": ("Роза", "#FF8FA8"),
}
DEFAULT_ACCENT = "signal"

# Поверхности (от самой тёмной)
BG = "#0A0A0B"
SIDEBAR = "#0F0F10"
SURFACE = "#141415"
SURFACE_2 = "#1B1B1D"
SURFACE_3 = "#242427"
INPUT = "#0D0D0E"
HAIRLINE = "#1F1F22"
HAIRLINE_2 = "#2A2A2E"

# Текст
TEXT = "#EDEDEF"
TEXT_2 = "#A0A0A6"
TEXT_3 = "#6B6B72"

# Смысловые цвета
OK = "#34D17A"
WARN = "#FFB23F"
ERR = "#FF5F5F"

# Совместимость со старыми именами
CARD, CARD_2, BORDER, BORDER_2, MUTED, FAINT = SURFACE, SURFACE_2, HAIRLINE, HAIRLINE_2, TEXT_2, TEXT_3

accent = ACCENTS[DEFAULT_ACCENT][1]
on_accent = "#0A0A0B"


def rgba(hex_color: str, alpha: float) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha})"


def readable_on(hex_color: str) -> str:
    c = QColor(hex_color)
    lum = 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()
    return "#0A0A0B" if lum > 0.45 else "#FFFFFF"


def load_fonts() -> None:
    for f in (paths.ASSETS / "fonts").glob("*.ttf"):
        QFontDatabase.addApplicationFont(str(f))


def font(px: float, weight: QFont.Weight = QFont.Normal, tracking: float = 0.0, tabular: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(["Inter", "Segoe UI Variable Text", "Segoe UI"])
    f.setPixelSize(int(round(px)))
    f.setWeight(weight)
    if tracking:
        f.setLetterSpacing(QFont.AbsoluteSpacing, tracking)
    if tabular:
        try:
            f.setFeature(QFont.Tag("tnum"), 1)
        except (AttributeError, TypeError):
            pass
    f.setHintingPreference(QFont.PreferNoHinting)
    return f


def mono_font(px: int = 12) -> QFont:
    f = QFont()
    f.setFamilies(["Cascadia Mono", "Consolas", "Courier New"])
    f.setPixelSize(px)
    return f


def apply(app: QApplication, accent_key: str) -> None:
    global accent, on_accent
    accent = ACCENTS.get(accent_key, ACCENTS[DEFAULT_ACCENT])[1]
    on_accent = readable_on(accent)
    app.setFont(font(13))
    app.setStyleSheet(stylesheet())


def _chevron() -> str:
    paths.CACHE.mkdir(parents=True, exist_ok=True)
    f = paths.CACHE / "chevron.svg"
    f.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="12" height="12" fill="none" '
        f'stroke="{TEXT_2}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">'
        f'<polyline points="7 10 12 15 17 10"/></svg>', encoding="utf-8")
    return f.as_posix()


def stylesheet() -> str:
    a = accent
    chevron = _chevron()
    return f"""
* {{ outline: none; }}
QWidget {{ color: {TEXT}; }}
QMainWindow, #Root, #Page, QDialog {{ background: {BG}; }}
QToolTip {{ background: {SURFACE_3}; color: {TEXT}; border: 1px solid {HAIRLINE_2}; border-radius: 6px; padding: 5px 8px; font-size: 12px; }}

/* ---------- боковое меню ---------- */
#Sidebar {{ background: {SIDEBAR}; border-right: 1px solid {HAIRLINE}; }}
QPushButton#Nav {{
    text-align: left; padding: 0 10px; min-height: 34px; border: none; border-radius: 8px;
    color: {TEXT_2}; background: transparent; font-size: 13px;
}}
QPushButton#Nav:hover {{ background: {rgba('#ffffff', 0.035)}; color: {TEXT}; }}
QPushButton#Nav:checked {{ background: {rgba('#ffffff', 0.065)}; color: {TEXT}; }}

/* ---------- текст ---------- */
QLabel[role="desc"] {{ color: {TEXT_2}; font-size: 13px; }}
QLabel[role="section"] {{ color: {TEXT_3}; }}
QLabel[role="rowtitle"] {{ font-size: 13px; }}
QLabel[role="sub"] {{ color: {TEXT_2}; font-size: 12px; }}
QLabel[role="muted"] {{ color: {TEXT_2}; }}
QLabel[role="faint"] {{ color: {TEXT_3}; font-size: 12px; }}
QLabel[role="badge"] {{
    color: {TEXT_2}; background: transparent; border: 1px solid {HAIRLINE_2}; border-radius: 4px;
    font-size: 9px; font-weight: 600; letter-spacing: 0.6px; padding: 1px 5px;
}}
QLabel[role="badge"][tone="warn"] {{ color: {WARN}; border-color: {rgba(WARN, 0.4)}; }}
QLabel[role="mono"] {{ font-family: "Cascadia Mono", Consolas; color: {TEXT_2}; font-size: 12px; }}
QLabel[role="error"] {{ color: {ERR}; font-size: 12px; }}

/* ---------- группы и строки ---------- */
#Group {{ background: {SURFACE}; border: 1px solid {HAIRLINE}; border-radius: 12px; }}
#Hero {{ background: {SURFACE}; border: 1px solid {HAIRLINE}; border-radius: 14px; }}
#Hairline {{ background: {HAIRLINE}; min-height: 1px; max-height: 1px; }}
#Row {{ background: transparent; }}
#Row[hover="true"]:hover {{ background: {rgba('#ffffff', 0.02)}; }}
#Row[active="true"] {{ background: {rgba('#ffffff', 0.04)}; }}

#Notice {{ background: {rgba(WARN, 0.06)}; border: 1px solid {rgba(WARN, 0.22)}; border-radius: 10px; }}
#Notice[kind="info"] {{ background: {rgba('#ffffff', 0.03)}; border: 1px solid {HAIRLINE_2}; }}

/* ---------- кнопки ---------- */
QPushButton {{
    background: {rgba('#ffffff', 0.06)}; border: 1px solid transparent; border-radius: 8px;
    padding: 0 12px; min-height: 30px; color: {TEXT}; font-size: 13px;
}}
QPushButton:hover {{ background: {rgba('#ffffff', 0.095)}; }}
QPushButton:pressed {{ background: {rgba('#ffffff', 0.05)}; }}
QPushButton:disabled {{ color: {TEXT_3}; background: {rgba('#ffffff', 0.03)}; }}
QPushButton[kind="primary"] {{ background: {TEXT}; color: {BG}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: #FFFFFF; }}
QPushButton[kind="primary"]:pressed {{ background: #D6D6D9; }}
QPushButton[kind="primary"]:disabled {{ background: {rgba('#ffffff', 0.12)}; color: {TEXT_3}; }}
QPushButton[kind="accent"] {{ background: {a}; color: {on_accent}; font-weight: 600; }}
QPushButton[kind="accent"]:hover {{ background: {QColor(a).lighter(108).name()}; }}
QPushButton[kind="danger"] {{ background: {rgba(ERR, 0.10)}; color: {ERR}; }}
QPushButton[kind="danger"]:hover {{ background: {rgba(ERR, 0.16)}; }}
QPushButton[kind="ghost"] {{ background: transparent; color: {TEXT_2}; padding: 0 8px; }}
QPushButton[kind="ghost"]:hover {{ background: {rgba('#ffffff', 0.05)}; color: {TEXT}; }}
QPushButton[kind="ghost"]:disabled {{ background: transparent; color: {TEXT_3}; }}
QPushButton[kind="icon"] {{ background: transparent; padding: 0; min-height: 28px; min-width: 28px; border-radius: 7px; }}
QPushButton[kind="icon"]:hover {{ background: {rgba('#ffffff', 0.07)}; }}
QPushButton[kind="link"] {{ background: transparent; color: {TEXT_2}; padding: 0; min-height: 20px; text-decoration: none; }}
QPushButton[kind="link"]:hover {{ color: {TEXT}; }}

/* ---------- сегменты ---------- */
#Segmented {{ background: {rgba('#ffffff', 0.04)}; border-radius: 8px; }}
QPushButton[kind="seg"] {{ background: transparent; border-radius: 6px; padding: 0 11px; min-height: 26px; color: {TEXT_2}; font-size: 12px; }}
QPushButton[kind="seg"]:hover {{ color: {TEXT}; }}
QPushButton[kind="seg"]:checked {{ background: {SURFACE_3}; color: {TEXT}; }}

/* ---------- поля ввода ---------- */
QLineEdit, QPlainTextEdit, QSpinBox, QComboBox {{
    background: {INPUT}; border: 1px solid {HAIRLINE_2}; border-radius: 8px;
    padding: 0 10px; min-height: 30px; color: {TEXT}; font-size: 13px;
    selection-background-color: {rgba(a, 0.35)}; selection-color: {TEXT};
}}
QPlainTextEdit {{ padding: 10px 12px; }}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover {{ border-color: {rgba('#ffffff', 0.16)}; }}
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {rgba(a, 0.7)}; }}
QLineEdit:read-only {{ color: {TEXT_2}; }}
QLineEdit[invalid="true"] {{ border-color: {ERR}; }}
QLineEdit[mono="true"] {{ font-family: "Cascadia Mono", Consolas; font-size: 12px; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QComboBox {{ padding-right: 26px; }}
QComboBox:disabled {{ color: {TEXT_3}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{
    background: {SURFACE_2}; border: 1px solid {HAIRLINE_2}; border-radius: 10px; padding: 4px;
    selection-background-color: {rgba('#ffffff', 0.07)}; selection-color: {TEXT}; outline: none;
}}
QComboBox QAbstractItemView::item {{ min-height: 28px; padding: 0 8px; border-radius: 6px; }}

/* ---------- прокрутка, прогресс, меню ---------- */
QScrollArea {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 6px 2px; }}
QScrollBar::handle:vertical {{ background: {rgba('#ffffff', 0.10)}; border-radius: 3px; min-height: 36px; }}
QScrollBar::handle:vertical:hover {{ background: {rgba('#ffffff', 0.18)}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px 6px; }}
QScrollBar::handle:horizontal {{ background: {rgba('#ffffff', 0.10)}; border-radius: 3px; min-width: 36px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

QProgressBar {{ background: {rgba('#ffffff', 0.06)}; border: none; border-radius: 1px; max-height: 2px; min-height: 2px; }}
QProgressBar::chunk {{ background: {a}; border-radius: 1px; }}

QMenu {{ background: {SURFACE_2}; border: 1px solid {HAIRLINE_2}; border-radius: 10px; padding: 5px; }}
QMenu::item {{ padding: 7px 22px 7px 12px; border-radius: 6px; color: {TEXT}; }}
QMenu::item:selected {{ background: {rgba('#ffffff', 0.07)}; }}
QMenu::item:disabled {{ color: {TEXT_3}; }}
QMenu::separator {{ height: 1px; background: {HAIRLINE_2}; margin: 5px 6px; }}
QMenu::indicator {{ width: 12px; height: 12px; margin-left: 4px; }}
"""
